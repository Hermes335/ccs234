"""Block devices network-wide through the router's own admin API.

Design
------
* One interface (``RouterControl``) for the app; one small driver per router
  family behind it. Changing routers means a different driver is detected; the
  app and the blocklist stay the same. Unsupported routers fall back to
  ``ManualDriver``, which only explains the steps.
* The router password is never written anywhere. ``unlock()`` keeps it in this
  process's memory only, and it is forgotten on ``lock()``, after IDLE_SECONDS
  without use, when the app's administrator signs out, or when the app exits.
* Each router action logs in, does the one change, verifies it by reading the
  list back, and logs out again (routers often allow only one admin session).
  A rejected password is never retried, because routers lock the account after
  a few failures.
* Drivers may only touch the router's MAC-filter *blacklist* entries. Every
  request goes through an allowlist of API methods and object paths, so other
  router settings cannot be changed even by a bug. The filter mode is never
  changed: if the router is in whitelist mode the app refuses, because adding
  an entry there would cut off every other device.
* The app records which MAC addresses it blocked (``router_blocks.json``, no
  secrets) so it only ever removes entries it added, and so the same list can be
  re-applied to a replacement router.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import random
import re
import threading
import time
import urllib.error
import urllib.request

from . import aes
from .access import default_path, validate_ip, validate_label
from .core import timestamp

IDLE_SECONDS = 600
HTTP_TIMEOUT = 15
MAX_CREDENTIAL = 128


class RouterError(RuntimeError):
    """The router could not do what was asked; nothing unsafe happened."""


class RouterAuthError(RouterError):
    """Login refused or session ended."""


class RouterSafetyError(RouterError):
    """The app refused because the change could harm the network."""


class RouterUnsupported(RouterError):
    """No driver for this router; only manual steps are available."""


# ----- helpers ----------------------------------------------------------------
MAC_RE = re.compile(r"[0-9A-Fa-f]{2}([:-]?)(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}")


def normalize_mac(value):
    """'aa-bb-cc-dd-ee-ff' -> 'AA:BB:CC:DD:EE:FF'; rejects broadcast/multicast/zero."""
    text = str(value or "").strip()
    if not MAC_RE.fullmatch(text):
        raise ValueError("Enter a MAC address such as AA:BB:CC:DD:EE:FF.")
    digits = re.sub(r"[:-]", "", text).upper()
    if digits in {"000000000000", "FFFFFFFFFFFF"} or int(digits[:2], 16) & 1:
        raise ValueError("That is not a single device's MAC address.")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def is_private_mac(mac):
    """Locally administered (randomised) MACs can change, so a block may not stick."""
    return bool(int(normalize_mac(mac)[:2], 16) & 2)


def local_macs():
    """MAC addresses of this computer's adapters (read locally, no packets)."""
    try:
        import psutil
        family = getattr(psutil, "AF_LINK", None)
        found = set()
        for addresses in psutil.net_if_addrs().values():
            for item in addresses:
                if item.family == family:
                    try:
                        found.add(normalize_mac(item.address))
                    except ValueError:
                        pass
        return found
    except Exception:
        return set()


def check_credential(value, what):
    value = str(value or "")
    if not value or len(value) > MAX_CREDENTIAL or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"Enter the router {what}.")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def http_transport(method, url, body=None, timeout=HTTP_TIMEOUT):
    """Plain HTTP to the router on the LAN (no proxy, no redirects). Returns (status, text)."""
    data = body.encode("utf-8") if isinstance(body, str) else body
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json; charset=utf-8"} if data else {})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read(1_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, OSError) as exc:
        raise RouterError(f"Could not reach the router: {getattr(exc, 'reason', exc)}") from None


# ----- drivers ----------------------------------------------------------------
class Driver:
    """Interface every router driver implements."""
    key = "base"
    label = "Router"
    supported = False
    capacity = 0

    def __init__(self, host, transport=None):
        self.host = validate_ip(host)
        self.transport = transport or http_transport

    def probe(self):
        """Return {'model': ...} if this driver recognises the router (no login), else None."""
        return None

    def login(self, username, password):
        raise RouterUnsupported(self.manual_hint())

    def logout(self):
        pass

    def filter_status(self):
        """{'mode': 'black'|'white'|..., 'enabled': True|False|None, 'entries': [{'id','mac','enabled'}]}."""
        raise RouterUnsupported(self.manual_hint())

    def add_block(self, mac):
        raise RouterUnsupported(self.manual_hint())

    def remove_block(self, entry_id):
        raise RouterUnsupported(self.manual_hint())

    def hosts(self):
        """[{'mac','ip','hostname','active'}] as the router sees them."""
        return []

    def manual_hint(self):
        return (f"This router is not supported for automatic blocking. Open http://{self.host}/ and add the "
                "device's MAC address to its MAC filter / blacklist / access control list.")


class ManualDriver(Driver):
    key = "manual"
    label = "Unsupported router (manual steps)"

    def probe(self):
        return {"model": ""}


class FiberhomeDriver(Driver):
    """Fiberhome ONTs (e.g. the Globe-supplied HG6145D2) using the /api/tmp JSON API.

    Requests are AES-128-CBC encrypted with the first 16 characters of a
    one-time session token as key and a fixed IV, exactly as the router's own
    web page does it. The login is tied to this computer's IP address.
    """
    key = "fiberhome"
    label = "Fiberhome"
    supported = True
    capacity = 32

    NOCHECK = "/api/tmp/FHNCAPIS"
    CHECK = "/api/tmp/FHAPIS"
    SIGN = "/api/sign/"
    IV = bytes(range(112, 128))
    MAC_FILTER = "X_FH_FireWall.MACFilter."
    MODE = "X_FH_FireWall.MACFMode"
    ENABLE = "X_FH_FireWall.MACFEnable"
    HOSTS = "InternetGatewayDevice.LANDevice.1.Hosts.Host."
    FILTER_NODE = {"Enable": "Enable", "MAC": "MAC", "TimeStart": "TimeStart", "TimeStop": "TimeStop"}
    READ_PATHS = {MODE, ENABLE, MAC_FILTER, HOSTS, "InternetGatewayDevice.DeviceInfo.ModelName"}
    LOGIN_ERRORS = {
        "1": "Someone is already logged in to the router's admin page. Log out there (or wait for it to time out) and try again.",
        "2": "The router locked logins after 3 wrong passwords. Wait 1 minute before trying again.",
        "3": "This router account is disabled. Use another router account.",
        "4": "The router rejected the username or password. The app did not retry, to avoid locking the router.",
    }

    def __init__(self, host, transport=None):
        super().__init__(host, transport)
        self.encrypted = None

    def _url(self, path, query=""):
        return f"http://{self.host}{path}" + (f"?{query}" if query else "")

    def _get_json(self, path, query):
        status, text = self.transport("GET", self._url(path, f"{query}&_={random.random()}"))
        if status != 200:
            raise RouterError(f"The router answered HTTP {status}.")
        try:
            return json.loads(text)
        except ValueError:
            raise RouterError("The router sent a reply this driver does not understand.") from None

    def _token(self):
        sid = str(self._get_json(self.NOCHECK, "ajaxmethod=get_refresh_sessionid").get("sessionid", ""))
        if len(sid) < 16 or not sid.isalnum():
            raise RouterError("The router did not hand out a session token.")
        return sid

    def _is_encrypted(self):
        if self.encrypted is None:
            self.encrypted = str(self._get_json(self.NOCHECK, "ajaxmethod=is_encrypt").get("enable")) == "1"
        return self.encrypted

    def _post(self, path, method, data_obj, decrypt_reply=True):
        sid = self._token()
        body = json.dumps({"dataObj": data_obj, "ajaxmethod": method, "sessionid": sid})
        key = sid[:16].encode()
        if self._is_encrypted():
            body = aes.cbc_encrypt(body.encode("utf-8"), key, self.IV).hex()
        status, text = self.transport("POST", self._url(path), body)
        if status == 418:
            raise RouterAuthError("The router ended the admin session (it may have been taken over by another login).")
        if status != 200:
            raise RouterError(f"The router answered HTTP {status}.")
        text = text.strip()
        if decrypt_reply and self.encrypted and text and not text.startswith(("{", "[")):
            try:
                text = aes.cbc_decrypt(bytes.fromhex(text), key, self.IV).decode("utf-8")
            except ValueError:
                raise RouterError("Could not decode the router's reply.") from None
        return text

    def _call(self, method, data_obj, check=True):
        """The only way this driver talks to the router API: allowlisted methods and paths."""
        if method == "get_value_by_xmlnode":
            if not data_obj or not set(data_obj.values()) <= self.READ_PATHS:
                raise RouterSafetyError("Blocked a read of a router setting this driver does not use.")
        elif method == "get_xml_childnode_value":
            if data_obj.get("url") not in {self.MAC_FILTER, self.HOSTS}:
                raise RouterSafetyError("Blocked a read of a router table this driver does not use.")
        elif method == "add_set_xmlnode":
            node = data_obj.get("setNode", {})
            if data_obj.get("url") != self.MAC_FILTER or node.get("url") != self.FILTER_NODE:
                raise RouterSafetyError("Blocked a router change outside the MAC filter list.")
        elif method == "del_xmlnode":
            if data_obj.get("url") != self.MAC_FILTER or not str(data_obj.get("index", "")).isdigit():
                raise RouterSafetyError("Blocked a router deletion outside the MAC filter list.")
        else:
            raise RouterSafetyError(f"Blocked router method {method!r}; it is not on this driver's allowlist.")
        text = self._post(self.CHECK if check else self.NOCHECK, method, data_obj)
        try:
            return json.loads(text) if text else {}
        except ValueError:
            return {"raw": text}

    @staticmethod
    def _rows(reply):
        rows = reply.get("data", reply) if isinstance(reply, dict) else reply
        return rows if isinstance(rows, list) else []

    # -- interface --
    def probe(self):
        try:
            if "enable" not in self._get_json(self.NOCHECK, "ajaxmethod=is_encrypt"):
                return None
        except RouterError:
            return None
        model = ""
        try:
            reply = self._call("get_value_by_xmlnode", {"ModelName": "InternetGatewayDevice.DeviceInfo.ModelName"}, check=False)
            model = str(reply.get("ModelName", ""))[:40]
        except RouterError:
            pass
        return {"model": model}

    def login(self, username, password):
        reply = self._post(self.SIGN + "DO_WEB_LOGIN", "DO_WEB_LOGIN",
                           {"username": username, "password": password}, decrypt_reply=False)
        code = reply.strip().strip('"').split("|")[0]
        if code != "0":
            raise RouterAuthError(self.LOGIN_ERRORS.get(code, "The router refused the login (unknown reason)."))

    def logout(self):
        try:
            self._post(self.SIGN + "DO_WEB_LOGOUT", "DO_WEB_LOGOUT", None, decrypt_reply=False)
        except RouterError:
            pass

    def filter_status(self):
        mode = str(self._call("get_value_by_xmlnode", {"MACFMode": self.MODE}).get("MACFMode", "")).lower()
        try:
            raw = str(self._call("get_value_by_xmlnode", {"MACFEnable": self.ENABLE}).get("MACFEnable", ""))
            enabled = {"1": True, "0": False}.get(raw)
        except (RouterAuthError, RouterSafetyError):
            raise
        except RouterError:  # Older firmware may not have this node.
            enabled = None
        entries, rows = [], self._rows(self._call("get_xml_childnode_value", {"url": self.MAC_FILTER, "node": self.FILTER_NODE}))
        for row in rows:
            try:
                entries.append({"id": str(int(row["child_node_idx"])), "mac": normalize_mac(row.get("MAC")),
                                "enabled": str(row.get("Enable")) == "1"})
            except (KeyError, ValueError, TypeError):
                continue  # Unreadable rows are left alone.
        return {"mode": mode, "enabled": enabled, "entries": entries, "total": len(rows)}

    def add_block(self, mac):
        self._call("add_set_xmlnode", {"url": self.MAC_FILTER, "setNode": {
            "url": dict(self.FILTER_NODE),
            "value": {"Enable": "1", "MAC": normalize_mac(mac), "TimeStart": "00:00", "TimeStop": "23:59"}}})

    def remove_block(self, entry_id):
        self._call("del_xmlnode", {"url": self.MAC_FILTER, "index": str(int(entry_id))})

    def hosts(self):
        node = {"MACAddress": "MACAddress", "IPAddress": "IPAddress", "HostName": "HostName", "Active": "Active"}
        found = []
        for row in self._rows(self._call("get_xml_childnode_value", {"url": self.HOSTS, "node": node})):
            try:
                found.append({"mac": normalize_mac(row.get("MACAddress")), "ip": str(row.get("IPAddress", "")),
                              "hostname": str(row.get("HostName", ""))[:64], "active": str(row.get("Active")) == "1"})
            except ValueError:
                continue
        return found


# Detection order: specific drivers first; ManualDriver always matches last.
DRIVERS = [FiberhomeDriver]


# ----- the app-facing control -------------------------------------------------
class RouterControl:
    def __init__(self, path=None, transport=None, drivers=None, clock=time.monotonic):
        self.path = Path(path) if path else default_path().with_name("router_blocks.json")
        self.transport = transport
        self.drivers = DRIVERS if drivers is None else drivers
        self.clock = clock
        self.state_lock = threading.RLock()
        self.work_lock = threading.Lock()  # one router conversation at a time
        self.host, self.driver, self.model, self.detected_at = "", None, "", ""
        self._credentials, self._last_used = None, 0.0  # memory only; never saved
        self.status, self.checked_at, self.error = None, "", ""
        self.blocks, self.load_error = {}, ""
        self._load()

    # -- ledger of what the app blocked (no secrets) --
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data.get("blocks", []):
                mac = normalize_mac(item["mac"])
                self.blocks[mac] = {"mac": mac, "ip": str(item.get("ip", "")), "label": validate_label(item.get("label")),
                                    "added_at": str(item.get("added_at") or timestamp()), "owned": item.get("owned") is not False}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.blocks, self.load_error = {}, f"Could not read {self.path}: {exc}"

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps({"version": 1, "blocks": list(self.blocks.values())}, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)

    # -- router selection --
    def set_host(self, host):
        host = host or ""
        with self.state_lock:
            if host == self.host:
                return
            self.lock()
            self.host, self.driver, self.model, self.detected_at = host, None, "", ""
            self.status, self.checked_at, self.error = None, "", ""

    def detect(self):
        with self.state_lock:
            host = self.host
        if not host:
            raise RouterError("Router address unknown. Refresh adapters on the Discovery page first.")
        chosen, info = None, None
        for cls in self.drivers:
            info = cls(host, self.transport).probe()
            if info is not None:
                chosen = cls(host, self.transport)
                break
        if chosen is None:
            chosen, info = ManualDriver(host, self.transport), {"model": ""}
        with self.state_lock:
            if host != self.host:
                return
            if self.driver is None or self.driver.key != chosen.key:
                self.lock()
            self.driver, self.model, self.detected_at = chosen, info.get("model", ""), timestamp()
            self.error = ""

    def _driver(self):
        with self.state_lock:
            driver = self.driver
        if driver is None:
            self.detect()
            with self.state_lock:
                driver = self.driver
        if not driver.supported:
            raise RouterUnsupported(driver.manual_hint())
        return driver

    # -- credentials (memory only) --
    def unlocked(self):
        with self.state_lock:
            if self._credentials and self.clock() - self._last_used > IDLE_SECONDS:
                self._credentials = None
            return self._credentials is not None

    def lock(self):
        with self.state_lock:
            self._credentials = None

    def unlock(self, username, password):
        """Check the password by logging in and reading the filter; keep it in memory only on success."""
        credentials = (check_credential(username, "username"), check_credential(password, "password"))
        self.lock()
        self._run(lambda driver, status: None, credentials=credentials)
        with self.state_lock:
            self._credentials, self._last_used = credentials, self.clock()

    @contextmanager
    def _session(self, credentials=None):
        driver = self._driver()
        if credentials is None:
            if not self.unlocked():
                raise RouterAuthError("Router controls are locked. Unlock them with the router's admin password.")
            with self.state_lock:
                credentials = self._credentials
        try:
            driver.login(*credentials)
        except RouterAuthError:
            self.lock()  # Never retry a refused password.
            raise
        try:
            yield driver
        finally:
            driver.logout()
            with self.state_lock:
                self._last_used = self.clock()

    def _run(self, action, credentials=None):
        """Login → read filter status → action(driver) → logout. Records status and errors."""
        if not self.work_lock.acquire(timeout=0.5):
            raise RouterError("Another router change is in progress. Try again in a moment.")
        try:
            with self._session(credentials) as driver:
                status = driver.filter_status()
                self._record(status)
                return action(driver, status)
        except RouterError as exc:
            with self.state_lock:
                self.error = str(exc)
            raise
        finally:
            self.work_lock.release()

    def _record(self, status):
        with self.state_lock:
            self.status, self.checked_at, self.error = status, timestamp(), ""

    # -- operations --
    def check(self):
        self._run(lambda driver, status: None)

    @staticmethod
    def _require_blacklist(status):
        mode = status.get("mode") or "unknown"
        if mode != "black":
            meaning = (" In whitelist mode an entry lets ONLY listed devices connect, which would cut off every other device."
                       if mode == "white" else "")
            raise RouterSafetyError(f"The router's MAC filter is in '{mode}' mode, not blacklist.{meaning} "
                                    "The app will not change that setting. Switch it to Blacklist on the router page if you want to use it.")

    def block(self, ip="", mac="", label="", protected_macs=()):
        """Add a device's MAC to the router's blacklist; returns {'mac','warnings'}."""
        ip = validate_ip(ip) if ip else ""
        label = validate_label(label)
        protected = {normalize_mac(m) for m in protected_macs if m}
        warnings = []

        def action(driver, status):
            self._require_blacklist(status)
            target = normalize_mac(mac) if mac else ""
            if not target:
                matches = [h for h in driver.hosts() if h["ip"] == ip]
                if not matches:
                    raise RouterError(f"No MAC address known for {ip}. Run Discovery so the app can read it, then try again.")
                target = matches[0]["mac"]
            if target in protected:
                raise RouterSafetyError("That MAC belongs to this computer or the router; blocking it would cut off this computer.")
            present = {e["mac"] for e in status["entries"]}
            owned = target not in present
            if owned:
                if status.get("total", len(status["entries"])) >= driver.capacity:
                    raise RouterError(f"The router's MAC filter is full ({driver.capacity} entries).")
                driver.add_block(target)
                after = driver.filter_status()
                self._record(after)
                if target not in {e["mac"] for e in after["entries"]}:
                    raise RouterError("The router did not keep the new entry; nothing was changed.")
            else:
                warnings.append("This MAC was already on the router's blacklist; the app will not remove an entry it did not add.")
            if (self.status or status).get("enabled") is False:
                warnings.append("The router reports MAC filtering as disabled, so the entry may not take effect.")
            if is_private_mac(target):
                warnings.append("This device uses a private (randomised) MAC. If it rejoins with a new one, block it again.")
            with self.state_lock:
                previous = self.blocks.get(target)
                self.blocks[target] = {"mac": target, "ip": ip, "label": label or (previous or {}).get("label", ""),
                                       "added_at": (previous or {}).get("added_at") or timestamp(),
                                       "owned": owned or bool(previous and previous["owned"])}
                self._save()
            return {"mac": target, "warnings": warnings}
        return self._run(action)

    def unblock(self, mac):
        """Remove an entry the app added. Entries the app did not add are left alone."""
        target = normalize_mac(mac)
        with self.state_lock:
            entry = self.blocks.get(target)
        if entry is None:
            raise ValueError(f"{target} is not on the app's router blocklist.")

        def action(driver, status):
            matches = [e for e in status["entries"] if e["mac"] == target]
            if matches and not entry["owned"]:
                raise RouterSafetyError("This entry was already on the router before the app blocked it. "
                                        "Remove it on the router page if you want it gone.")
            if len(matches) > 1:
                raise RouterSafetyError("The router lists this MAC more than once; remove it on the router page.")
            if matches:
                driver.remove_block(matches[0]["id"])
                after = driver.filter_status()
                self._record(after)
                if target in {e["mac"] for e in after["entries"]}:
                    raise RouterError("The router still lists the device; nothing else was changed.")
            with self.state_lock:
                self.blocks.pop(target, None)
                self._save()
        self._run(action)

    def forget(self, mac):
        """Drop an entry from the app's list without touching the router."""
        target = normalize_mac(mac)
        with self.state_lock:
            if self.blocks.pop(target, None) is None:
                raise ValueError(f"{target} is not on the app's router blocklist.")
            self._save()

    def reapply(self, protected_macs=()):
        """Push the app's list to the router (e.g. after replacing it). Returns counts."""
        protected = {normalize_mac(m) for m in protected_macs if m}

        def action(driver, status):
            self._require_blacklist(status)
            present = {e["mac"] for e in status["entries"]}
            with self.state_lock:
                wanted = [m for m in self.blocks if m not in present and m not in protected]
            room = driver.capacity - status.get("total", len(status["entries"]))
            if len(wanted) > room:
                raise RouterError(f"The router has room for {room} more entries; {len(wanted)} are needed.")
            for mac in wanted:
                driver.add_block(mac)
            after = driver.filter_status()
            self._record(after)
            missing = [m for m in wanted if m not in {e["mac"] for e in after["entries"]}]
            with self.state_lock:
                for mac in wanted:
                    if mac not in missing:
                        self.blocks[mac]["owned"] = True
                self._save()
            return {"added": len(wanted) - len(missing), "already": len(present & set(self.blocks)), "missing": missing}
        return self._run(action)

    def blocked_macs(self):
        with self.state_lock:
            return set(self.blocks)

    # -- view --
    def state(self):
        unlocked = self.unlocked()
        with self.state_lock:
            driver, status = self.driver, self.status
            present = None if status is None else {e["mac"] for e in status["entries"]}
            remaining = max(0, int(IDLE_SECONDS - (self.clock() - self._last_used))) if unlocked else 0
            return {
                "host": self.host, "detected": driver is not None, "driver": driver.key if driver else "",
                "label": driver.label if driver else "", "model": self.model, "supported": bool(driver and driver.supported),
                "unlocked": unlocked, "username": self._credentials[0] if unlocked else "", "idle_seconds_left": remaining,
                "mode": status.get("mode") if status else "", "filter_enabled": status.get("enabled") if status else None,
                "used": status.get("total", len(status["entries"])) if status else None, "capacity": driver.capacity if driver else 0,
                "checked_at": self.checked_at, "error": self.error, "load_error": self.load_error, "path": str(self.path),
                "blocks": [{**b, "on_router": None if present is None else b["mac"] in present}
                           for b in sorted(self.blocks.values(), key=lambda b: b["added_at"])],
            }
