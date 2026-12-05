"""Local web UI, JSON API and background workers for the network monitor."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import mimetypes
from pathlib import Path
import tempfile
import threading
from urllib.parse import parse_qs, urlsplit
import webbrowser

from .access import LISTS, AccessList, DeviceNames, validate_ip, validate_label
from .auth import AdminAuth
from .core import recommendations, run_dict, timestamp
from .firewall import Firewall
from .identify import describe, identify
from .insights import build as build_insights
from .monitor import INTERVALS_MS, Monitor, MonitorManager
from .network import arp_table, authorize_target, discover, gateway_for, local_interfaces, ping, windows_probe
from .reports import save_report, snapshot, text_report
from .router import RouterControl, local_macs, normalize_mac

WEB_DIR = Path(__file__).with_name("web")
MAX_MAP_DEVICES = 40


class MonitorService:
    def __init__(self, access=None, auth=None, firewall=None, transport=None, names=None, identifier=identify,
                 router=None, own_macs=local_macs):
        self.lock = threading.RLock()
        self.interfaces, self.runs, self.discovery = [], [], None
        self.adapters_checked = False
        self.selected = None
        self.authorized = False
        self.busy = False
        self.operation = ""
        self.progress = "Ready. No probes run."
        self.error = ""
        self.cancel = threading.Event()
        self.access = access or AccessList()
        self.auth = auth or AdminAuth()
        self.firewall = firewall or Firewall()
        self.transport = transport or windows_probe
        self.monitors = MonitorManager()
        self.macs = {}
        self.names = names or DeviceNames()
        self.identifier = identifier
        self.identities = {}  # ip -> identify.describe() result from the last identification
        self.firewall_lock = threading.Lock()  # one firewall change at a time
        self.firewall_rules, self.firewall_checked, self.firewall_error = [], "", ""
        self.router = router or RouterControl()
        self.own_macs = own_macs

    # ----- state -------------------------------------------------------------
    def gateway(self):
        interface = self.current_interface()
        return interface.get("gateway", "") if interface else ""

    def identity(self, ip, hostname=""):
        """Best-known identity; an administrator-assigned name always wins."""
        mac = self.macs.get(ip, "")
        info = dict(self.identities.get(ip) or describe(ip, mac, gateway=self.gateway(), hostname=hostname))
        custom = self.names.get(ip, mac)
        if custom:
            info.update(display=custom, custom=True)
        return info

    def router_blocked(self, ip):
        mac = self.macs.get(ip, "")
        try:
            return bool(mac) and normalize_mac(mac) in self.router.blocked_macs()
        except ValueError:
            return False

    def device_dict(self, run):
        return {**run_dict(run), "access": self.access.classify(run.ip), "mac": self.macs.get(run.ip, ""),
                "identity": self.identity(run.ip, run.hostname), "router_blocked": self.router_blocked(run.ip)}

    def access_state(self):
        with self.lock:
            rules = set(self.firewall_rules)
            checked, error = self.firewall_checked, self.firewall_error
        entries = [{**e, "rule_present": e["ip"] in rules} for e in self.access.items()]
        listed = {e["ip"] for e in entries}
        return {
            "entries": entries, "path": str(self.access.path), "load_error": self.access.load_error,
            "firewall": {**self.firewall.status(), "rules": sorted(rules), "checked_at": checked,
                         "error": error, "orphan_rules": sorted(rules - listed)},
        }

    def current_interface(self):
        with self.lock:
            if self.selected is None or not 0 <= self.selected < len(self.interfaces):
                return None
            return self.interfaces[self.selected]

    def network_map(self, devices, monitors):
        """Nodes for the map: router, this computer, responders and monitored targets."""
        interface = self.current_interface()
        live = {m["ip"]: m for m in monitors}
        nodes, seen = [], set()

        def add(ip, role, hostname="", rtt=None):
            if not ip or ip in seen:
                return
            seen.add(ip)
            m = live.get(ip)
            nodes.append({
                "ip": ip, "role": role, "hostname": hostname, "mac": self.macs.get(ip, ""),
                "access": self.access.classify(ip), "rtt_ms": rtt, "identity": self.identity(ip, hostname),
                "router_blocked": self.router_blocked(ip),
                "monitor": None if m is None else {k: m[k] for k in ("running", "health", "current_ms", "current_state", "jitter_ms", "loss_percent")},
            })
        if interface:
            add(interface.get("gateway", ""), "router")
            add(interface["ip"], "self", interface["hostname"])
        for d in devices:
            add(d["ip"], "device", d["hostname"], d["statistics"]["average_ms"])
        for m in monitors:
            add(m["ip"], "device", m["target"] if m["target"] != m["ip"] else "")
        # Blocklisted devices are never probed, so keep them visible here to allow unblocking.
        if interface:
            net = ipaddress.IPv4Network(interface["network"])
            for entry in self.access.items():
                if entry["list"] == "block" and ipaddress.IPv4Address(entry["ip"]) in net:
                    add(entry["ip"], "device", entry["label"])
        hidden = max(0, sum(n["role"] == "device" for n in nodes) - MAX_MAP_DEVICES)
        if hidden:
            kept, count = [], 0
            for n in nodes:
                if n["role"] != "device" or count < MAX_MAP_DEVICES:
                    kept.append(n)
                    count += n["role"] == "device"
            nodes = kept
        nodes.sort(key=lambda n: ({"router": 0, "self": 1}.get(n["role"], 2), ipaddress.IPv4Address(n["ip"])))
        return {"network": interface["network"] if interface else "", "gateway": interface.get("gateway", "") if interface else "",
                "nodes": nodes, "hidden": hidden}

    def state(self, admin=False):
        with self.lock:
            last = self.runs[-1] if self.runs else None
            runs = list(self.discovery.devices) if self.discovery else []
            devices = [self.device_dict(run) for run in runs]
            discovery = None if self.discovery is None else {
                "network": self.discovery.network, "cancelled": self.discovery.cancelled,
                "tested": len(self.discovery.runs), "skipped": self.discovery.skipped, "devices": devices,
            }
            base = {
                "interfaces": self.interfaces, "adapters_checked": self.adapters_checked,
                "selected": self.selected, "authorized": self.authorized, "busy": self.busy,
                "operation": self.operation, "progress": self.progress, "error": self.error,
                "discovery": discovery, "runs": [run_dict(run) for run in self.runs],
                "latest": run_dict(last) if last else None,
            }
        monitors = self.monitors.summaries()
        access = self.access_state()
        interface = self.current_interface()
        gateway = interface.get("gateway", "") if interface else ""
        self.router.set_host(gateway)
        router = self.router.state()
        return {
            "router": {**router, **({} if admin else {"username": ""})},
            **base,
            "auth": {"configured": self.auth.configured(), "admin": admin, "username": self.auth.username() if admin else ""},
            "access": access,
            "monitors": monitors,
            "map": self.network_map(devices, monitors),
            "action_items": build_insights(
                interfaces=base["interfaces"], discovery=discovery, latest=last, monitors=monitors,
                access_entries=access["entries"], gateway=gateway, firewall_admin=access["firewall"]["admin"],
                router=router),
            # The router and this computer are never "unknown devices".
            "recommendations": self.access.advice(
                [r for r in runs if r.ip not in {i["ip"] for i in base["interfaces"]} | {gateway}]) + recommendations(last),
        }

    # ----- background operations --------------------------------------------
    def start(self, name, work, done):
        with self.lock:
            if self.busy:
                raise ValueError("Another operation is already running.")
            self.busy, self.operation, self.error = True, name, ""
            self.progress = f"Working: {name}."
            self.cancel.clear()

        def worker():
            try:
                result = work()
                done(result)
            except Exception as exc:
                with self.lock:
                    self.error = f"{type(exc).__name__}: {exc}"
            finally:
                with self.lock:
                    self.busy = False
                    self.progress = "Cancelled." if self.cancel.is_set() else f"Completed: {name}."
        threading.Thread(target=worker, daemon=True).start()

    def read_arp(self):
        try:
            table = arp_table()
        except OSError:
            return
        with self.lock:
            self.macs.update(table)

    def refresh(self):
        def work():
            try:
                items = local_interfaces()
                for item in items:  # Routing table read only; no packets are sent.
                    try:
                        item["gateway"] = gateway_for(item["network"])
                    except OSError:
                        item["gateway"] = ""
                self.read_arp()
                return items
            finally:  # A failed read still ends "loading"; the error is shown separately.
                with self.lock:
                    self.adapters_checked = True

        def done(items):
            with self.lock:
                self.interfaces = items
                self.selected = 0 if items else None
                self.authorized = False
        self.start("refresh adapters", work, done)

    def configure(self, payload):
        with self.lock:
            index = payload.get("adapter")
            if index is None:
                self.selected, self.authorized = None, False
                return
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.interfaces):
                raise ValueError("Choose a listed local adapter.")
            self.selected = index
            self.authorized = payload.get("authorized") is True

    def selected_interface(self):
        with self.lock:
            if self.selected is None or not 0 <= self.selected < len(self.interfaces):
                raise ValueError("Refresh and select a local adapter first.")
            if not self.authorized:
                raise PermissionError("Confirm that you own or may test this network (Discovery page).")
            return self.interfaces[self.selected]

    def start_discovery(self, payload):
        interface = self.selected_interface()
        cidr = str(payload.get("subnet", interface["network"]))

        def work():
            result = discover(cidr, authorized=True, local_network=interface["network"], cancel=self.cancel,
                              transport=self.transport, progress=self.set_progress, blocked=self.access.blocked())
            self.read_arp()  # Discovery just filled the ARP cache.
            identities = {} if self.cancel.is_set() else self.run_identify(interface, result.devices)
            return result, identities

        def done(output):
            result, identities = output
            with self.lock:
                self.identities.update(identities)
            self.set_discovery(result)
        self.start("discovery", work, done)

    def run_identify(self, interface, runs):
        def progress(done, total):
            with self.lock:
                self.progress = f"Identifying devices: {done} of {total}."
        devices = [(r.ip, self.macs.get(r.ip, ""), r.hostname) for r in runs if r.ip != interface["ip"]]
        return self.identifier(devices, local_ip=interface["ip"], network=interface["network"],
                               gateway=interface.get("gateway", ""), cancel=self.cancel, progress=progress)

    def start_identify(self, payload):
        interface = self.selected_interface()
        with self.lock:
            runs = list(self.discovery.devices) if self.discovery else []
        if not runs:
            raise ValueError("Run Discovery first; identification uses the devices it found.")

        def done(identities):
            with self.lock:
                self.identities.update(identities)
        self.start("device identification", lambda: (self.read_arp(), self.run_identify(interface, runs))[1], done)

    def rename_device(self, payload):
        ip = validate_ip(payload.get("ip", ""))
        self.names.set(ip, self.macs.get(ip, ""), payload.get("name", ""))

    def start_ping(self, payload):
        interface = self.selected_interface()
        target = str(payload.get("target", ""))
        try:
            count = int(payload.get("count", 4))
        except (ValueError, TypeError):
            raise ValueError("Choose between 1 and 50 packets.") from None

        def done(result):
            with self.lock:
                self.runs.append(result)
        self.start("connectivity test", lambda: ping(target, authorized=True,
            allowed_network=interface["network"], count=count, cancel=self.cancel,
            transport=self.transport, blocked=self.access.blocked()), done)

    def set_progress(self, done, total):
        with self.lock:
            self.progress = f"Discovery: {done} of {total} targets completed."

    def set_discovery(self, result):
        with self.lock:
            self.discovery = result

    # ----- live monitors -----------------------------------------------------
    def start_monitor(self, payload):
        interface = self.selected_interface()
        try:
            interval = int(payload.get("interval_ms", 1000))
        except (TypeError, ValueError):
            raise ValueError("Choose an interval of 1, 2 or 5 seconds.") from None
        if interval not in INTERVALS_MS:
            raise ValueError("Choose an interval of 1, 2 or 5 seconds.")
        target, ip = authorize_target(str(payload.get("target", "")), interface["network"],
                                      blocked=self.access.blocked())
        self.monitors.start(Monitor(ip, target, interval, self.transport,
                                    is_blocked=lambda address: address in self.access.blocked()))

    def monitor_series(self, query):
        ip = validate_ip(query.get("ip", [""])[0])
        try:
            since = int(query.get("since", ["0"])[0])
        except ValueError:
            since = 0
        monitor = self.monitors.get(ip)
        if monitor is None:
            raise ValueError(f"No live monitor for {ip}.")
        return {"summary": monitor.summary(), "samples": monitor.series(since)}

    # ----- access control (admin) ------------------------------------------
    def refresh_firewall_rules(self):
        try:
            rules, error = self.firewall.rules(), ""
        except Exception as exc:
            rules, error = None, str(exc)
        with self.lock:
            if rules is not None:
                self.firewall_rules = rules
            self.firewall_checked, self.firewall_error = timestamp(), error

    def access_set(self, payload):
        """Add or move an address. Firewall work happens first so a refused change saves nothing."""
        ip, label = validate_ip(payload.get("ip", "")), validate_label(payload.get("label", ""))
        list_name = payload.get("list")
        if list_name not in LISTS:
            raise ValueError("Choose the allowlist or the blocklist.")
        want_rule = list_name == "block" and payload.get("firewall") is True
        if list_name == "block":
            with self.lock:
                own = {i["ip"] for i in self.interfaces}
                gateways = {i.get("gateway") for i in self.interfaces} - {""}
            if ip in own:
                raise ValueError("That is this computer's own address; it cannot be blocked.")
            if ip in gateways:
                raise ValueError("That is your router. Blocking it would cut this computer off from the network and internet.")
        with self.firewall_lock:
            try:
                with self.lock:
                    has_rule = ip in self.firewall_rules
                if want_rule:
                    self.firewall.block(ip)
                elif has_rule:
                    self.firewall.unblock(ip)
                self.access.set(ip, list_name, label, firewall=want_rule)
            finally:
                self.refresh_firewall_rules()

    def access_remove(self, payload):
        ip = validate_ip(payload.get("ip", ""))
        with self.firewall_lock:
            try:
                with self.lock:
                    has_rule = ip in self.firewall_rules
                if has_rule:
                    self.firewall.unblock(ip)
                self.access.remove(ip)
            finally:
                self.refresh_firewall_rules()

    def protected_ips(self):
        with self.lock:
            return {i["ip"] for i in self.interfaces} | ({i.get("gateway") for i in self.interfaces} - {""})

    def access_bulk(self, payload):
        """Trust, block or unblock many selected devices in one step; returns a summary."""
        action, ips = payload.get("action"), payload.get("ips")
        if action not in {"allow", "block", "unblock"}:
            raise ValueError("Choose trust, block or unblock.")
        if not isinstance(ips, list) or not 1 <= len(ips) <= 256:
            raise ValueError("Select between 1 and 256 devices.")
        ips = list(dict.fromkeys(validate_ip(ip) for ip in ips))
        skipped = []
        if action == "block":
            protected = self.protected_ips()
            skipped = [{"ip": ip, "reason": "router or this computer"} for ip in ips if ip in protected]
            ips = [ip for ip in ips if ip not in protected]
        elif action == "unblock":
            listed = {e["ip"] for e in self.access.items() if e["list"] == "block"}
            skipped = [{"ip": ip, "reason": "not blocked"} for ip in ips if ip not in listed]
            ips = [ip for ip in ips if ip in listed]
        want_rule = action == "block" and payload.get("firewall") is True
        with self.firewall_lock:
            try:
                with self.lock:
                    rules = set(self.firewall_rules)
                if want_rule:
                    self.firewall.block_many(ips)
                elif action in {"allow", "unblock"}:
                    self.firewall.unblock_many([ip for ip in ips if ip in rules])
                for ip in ips:
                    if action == "unblock":
                        self.access.remove(ip)
                        continue
                    existing = self.access.get(ip)
                    label = existing["label"] if existing and existing["label"] else self.identity(ip)["display"]
                    self.access.set(ip, action, label, firewall=want_rule or (action == "block" and ip in rules))
            finally:
                self.refresh_firewall_rules()
        return {"action": action, "done": ips, "skipped": skipped}

    def firewall_remove_all(self):
        with self.firewall_lock:
            try:
                self.firewall.remove_all()
                for entry in self.access.items():
                    if entry["firewall"]:
                        self.access.mark_firewall(entry["ip"], False)
            finally:
                self.refresh_firewall_rules()

    # ----- router (network-wide blocking, admin) ------------------------------
    def protected_macs(self):
        """This computer's adapters and the router itself can never be blocked."""
        found = set(self.own_macs())
        with self.lock:
            gateways = {i.get("gateway") for i in self.interfaces} - {""}
            found |= {self.macs[g] for g in gateways if g in self.macs}
        return found

    def router_prepare(self):
        self.router.set_host(self.gateway())

    def router_block(self, payload):
        ip = validate_ip(payload.get("ip", ""))
        if ip in self.protected_ips():
            raise ValueError("That is the router or this computer; it cannot be blocked.")
        self.read_arp()
        self.router_prepare()
        label = validate_label(payload.get("label", "")) or self.identity(ip)["display"]
        return self.router.block(ip=ip, mac=self.macs.get(ip, ""), label=label, protected_macs=self.protected_macs())

    def router_reapply(self):
        self.router_prepare()
        return self.router.reapply(protected_macs=self.protected_macs())

    # ----- reports -----------------------------------------------------------
    def report(self, fmt):
        if fmt not in {"txt", "json", "pdf"}:
            raise ValueError("Choose TXT, JSON or PDF.")
        current = self.state()
        with self.lock:
            data = snapshot(self.interfaces, self.discovery, self.runs, access=current["access"],
                            monitors=current["monitors"], action_items=current["action_items"],
                            devices=current["map"]["nodes"])
        if fmt == "json":
            return json.dumps(data, indent=2, ensure_ascii=False).encode(), "application/json", "network_report.json"
        if fmt == "txt":
            return text_report(data).encode(), "text/plain; charset=utf-8", "network_report.txt"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "network_report.pdf"
            save_report(path, data)
            content = path.read_bytes()
        return content, "application/pdf", "network_report.pdf"


SERVICE = MonitorService()

# Routes that change who/what is trusted or blocked need the signed-in administrator.
ADMIN_ROUTES = {"/api/access/set", "/api/access/remove", "/api/access/bulk", "/api/devices/rename",
                "/api/firewall/remove-all", "/api/auth/password", "/api/router/detect", "/api/router/unlock",
                "/api/router/lock", "/api/router/check", "/api/router/block", "/api/router/unblock",
                "/api/router/reapply", "/api/router/forget"}


class Handler(BaseHTTPRequestHandler):
    server_version = "CCS234Local/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_bytes(self, content, content_type, status=200, filename=None, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in headers:
            self.send_header(name, value)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, data, status=200, headers=()):
        self.send_bytes(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status, headers=headers)

    def local_request(self):
        host, port = self.server.server_address[:2]
        expected_host = f"{host}:{port}"
        origin = self.headers.get("Origin")
        return (self.client_address[0] == host and self.headers.get("Host") == expected_host
                and (origin is None or origin == f"http://{expected_host}"))

    # Cookies are per host, not per port, so the name carries the port.
    def cookie_name(self):
        return f"nw_session_{self.server.server_address[1]}"

    def session_token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.cookie_name():
                return value
        return ""

    def session_cookie(self, token):
        if token:
            return ("Set-Cookie", f"{self.cookie_name()}={token}; HttpOnly; SameSite=Strict; Path=/")
        return ("Set-Cookie", f"{self.cookie_name()}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")

    def is_admin(self):
        return SERVICE.auth.check(self.session_token())

    def do_GET(self):
        if not self.local_request():
            return self.send_json({"error": "This local app accepts requests only from its browser session."}, 403)
        url = urlsplit(self.path)
        if url.path == "/api/state":
            return self.send_json(SERVICE.state(admin=self.is_admin()))
        if url.path == "/api/monitor/series":
            try:
                return self.send_json(SERVICE.monitor_series(parse_qs(url.query)))
            except Exception as exc:
                return self.send_json({"error": str(exc)}, 400)
        if url.path == "/api/report":
            try:
                fmt = parse_qs(url.query).get("format", [""])[0]
                body, kind, name = SERVICE.report(fmt)
                return self.send_bytes(body, kind, filename=name)
            except Exception as exc:
                return self.send_json({"error": str(exc)}, 400)
        route = "/index.html" if url.path == "/" else url.path
        file = (WEB_DIR / route.lstrip("/")).resolve()
        if file.parent != WEB_DIR.resolve() or not file.is_file():
            return self.send_json({"error": "Not found"}, 404)
        return self.send_bytes(file.read_bytes(), mimetypes.guess_type(file)[0] or "application/octet-stream")

    def do_POST(self):
        try:
            if not self.local_request():
                return self.send_json({"error": "This local app accepts requests only from its browser session."}, 403)
            length = int(self.headers.get("Content-Length", "0"))
            if length > 16384:
                return self.send_json({"error": "Request is too large."}, 413)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            path, headers, extra = self.path, [], {}
            if path in ADMIN_ROUTES and not self.is_admin():
                return self.send_json({"error": "Sign in as administrator to do this."}, 401)
            if path == "/api/auth/setup":
                headers.append(self.session_cookie(SERVICE.auth.setup(payload.get("username"), payload.get("password"))))
            elif path == "/api/auth/login":
                headers.append(self.session_cookie(SERVICE.auth.login(payload.get("username"), payload.get("password"))))
            elif path == "/api/auth/logout":
                SERVICE.auth.logout(self.session_token())
                SERVICE.router.lock()  # The router password never outlives the admin session.
                headers.append(self.session_cookie(""))
            elif path == "/api/auth/password":
                SERVICE.auth.change_password(self.session_token(), payload.get("current"), payload.get("new"))
            elif path == "/api/adapters/refresh":
                SERVICE.refresh()
            elif path == "/api/configure":
                SERVICE.configure(payload)
            elif path == "/api/discovery":
                SERVICE.start_discovery(payload)
            elif path == "/api/ping":
                SERVICE.start_ping(payload)
            elif path == "/api/cancel":
                SERVICE.cancel.set()
            elif path == "/api/monitor/start":
                SERVICE.start_monitor(payload)
            elif path == "/api/monitor/stop":
                SERVICE.monitors.stop(validate_ip(payload.get("ip", "")))
            elif path == "/api/monitor/remove":
                SERVICE.monitors.remove(validate_ip(payload.get("ip", "")))
            elif path == "/api/access/set":
                SERVICE.access_set(payload)
            elif path == "/api/access/remove":
                SERVICE.access_remove(payload)
            elif path == "/api/access/bulk":
                extra["bulk"] = SERVICE.access_bulk(payload)
            elif path == "/api/devices/rename":
                SERVICE.rename_device(payload)
            elif path == "/api/identify":
                SERVICE.start_identify(payload)
            elif path == "/api/firewall/refresh":
                SERVICE.refresh_firewall_rules()
            elif path == "/api/firewall/remove-all":
                SERVICE.firewall_remove_all()
            elif path == "/api/router/detect":
                SERVICE.router_prepare()
                SERVICE.router.detect()
            elif path == "/api/router/unlock":
                SERVICE.router_prepare()
                SERVICE.router.unlock(payload.get("username"), payload.get("password"))
                payload.pop("password", None)
            elif path == "/api/router/lock":
                SERVICE.router.lock()
            elif path == "/api/router/check":
                SERVICE.router_prepare()
                SERVICE.router.check()
            elif path == "/api/router/block":
                extra["router_result"] = SERVICE.router_block(payload)
            elif path == "/api/router/unblock":
                SERVICE.router_prepare()
                SERVICE.router.unblock(payload.get("mac", ""))
            elif path == "/api/router/reapply":
                extra["router_result"] = SERVICE.router_reapply()
            elif path == "/api/router/forget":
                SERVICE.router.forget(payload.get("mac", ""))
            else:
                return self.send_json({"error": "Not found"}, 404)
            admin = self.is_admin() if path not in {"/api/auth/setup", "/api/auth/login", "/api/auth/logout"} \
                else path != "/api/auth/logout"
            return self.send_json({**SERVICE.state(admin=admin), **extra}, 202, headers=headers)
        except PermissionError as exc:
            return self.send_json({"error": str(exc)}, 403)
        except Exception as exc:
            return self.send_json({"error": str(exc)}, 400)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    server = LocalServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"CCS 234 Network Monitor is running at {url}", flush=True)
    if SERVICE.firewall.status()["admin"]:
        print("Running as administrator: blocklist entries can be applied to Windows Firewall.", flush=True)
    threading.Thread(target=SERVICE.refresh_firewall_rules, daemon=True).start()
    SERVICE.refresh()  # Reads local adapter settings only; no packets are sent.
    try:
        webbrowser.open(url)
    except Exception:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        SERVICE.cancel.set()
    finally:
        SERVICE.monitors.stop_all()
        server.server_close()


if __name__ == "__main__":
    main()
