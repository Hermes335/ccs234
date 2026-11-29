"""Persistent device allowlist / blocklist.

The allowlist marks trusted devices so discovery can flag unknown ones. The
blocklist stops this application from probing an address and can optionally be
mirrored to Windows Firewall (see firewall.py). Neither list controls what other
devices may do on the network; that is the router's job.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import threading

from .core import timestamp

LISTS = ("allow", "block")
MAX_ENTRIES = 512
MAX_LABEL = 64


def default_path():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "CCS234NetworkMonitor" / "access_list.json"


def validate_ip(value):
    """Accept a single unicast IPv4 address only; hostnames can change owner."""
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ipaddress.AddressValueError:
        raise ValueError("Enter a single IPv4 address, for example 192.168.1.20.") from None
    if (address.is_loopback or address.is_unspecified or address.is_multicast
            or address.is_reserved or str(address) == "255.255.255.255"):
        raise ValueError("Enter a unicast IPv4 address (not loopback, multicast or broadcast).")
    return str(address)


def validate_label(value):
    label = " ".join(str(value or "").split())
    if len(label) > MAX_LABEL:
        raise ValueError(f"Labels are limited to {MAX_LABEL} characters.")
    return label


class DeviceNames:
    """Administrator-assigned device names, keyed by MAC (stable across DHCP) or by IP."""

    def __init__(self, path=None):
        self.path = Path(path) if path else default_path().with_name("device_names.json")
        self.lock = threading.RLock()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.names = {str(k): validate_label(v) for k, v in data.get("names", {}).items()}
        except (OSError, ValueError, AttributeError):
            self.names = {}

    @staticmethod
    def key(ip, mac=""):
        digits = "".join(ch for ch in str(mac or "").upper() if ch in "0123456789ABCDEF")
        return f"mac:{digits}" if len(digits) == 12 else f"ip:{validate_ip(ip)}"

    def get(self, ip, mac=""):
        with self.lock:
            return self.names.get(self.key(ip, mac)) or self.names.get(f"ip:{ip}", "")

    def set(self, ip, mac, name):
        name = validate_label(name)
        with self.lock:
            key = self.key(ip, mac)
            if name:
                self.names[key] = name
            else:
                self.names.pop(key, None)
                self.names.pop(f"ip:{validate_ip(ip)}", None)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps({"version": 1, "names": self.names}, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)


class AccessList:
    def __init__(self, path=None):
        self.path = Path(path) if path else default_path()
        self.lock = threading.RLock()
        self.entries = {}
        self.load_error = ""
        self.load()

    def load(self):
        with self.lock:
            self.entries = {}
            if not self.path.exists():
                return
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for item in data.get("entries", []):
                    ip = validate_ip(item["ip"])
                    if item.get("list") not in LISTS:
                        raise ValueError(f"Unknown list for {ip}.")
                    self.entries[ip] = {
                        "ip": ip, "list": item["list"], "label": validate_label(item.get("label")),
                        "added_at": str(item.get("added_at") or timestamp()),
                        "firewall": item.get("firewall") is True and item["list"] == "block",
                    }
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                # Keep the broken file untouched for the user; start with empty lists.
                self.entries = {}
                self.load_error = f"Could not read {self.path}: {exc}"

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps({"version": 1, "entries": self.items()}, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
            self.load_error = ""

    def items(self):
        with self.lock:
            return sorted((dict(e) for e in self.entries.values()), key=lambda e: ipaddress.IPv4Address(e["ip"]))

    def get(self, ip):
        with self.lock:
            entry = self.entries.get(validate_ip(ip))
            return dict(entry) if entry else None

    def set(self, ip, list_name, label="", firewall=False):
        """Add or move an address; an address is on at most one list."""
        if list_name not in LISTS:
            raise ValueError("Choose the allowlist or the blocklist.")
        ip, label = validate_ip(ip), validate_label(label)
        with self.lock:
            if ip not in self.entries and len(self.entries) >= MAX_ENTRIES:
                raise ValueError(f"Lists are limited to {MAX_ENTRIES} addresses.")
            previous = self.entries.get(ip)
            self.entries[ip] = {
                "ip": ip, "list": list_name, "label": label,
                "added_at": previous["added_at"] if previous and previous["list"] == list_name else timestamp(),
                "firewall": bool(firewall) and list_name == "block",
            }
            self.save()
            return dict(self.entries[ip])

    def mark_firewall(self, ip, applied):
        with self.lock:
            entry = self.entries.get(validate_ip(ip))
            if entry:
                entry["firewall"] = bool(applied) and entry["list"] == "block"
                self.save()

    def remove(self, ip):
        ip = validate_ip(ip)
        with self.lock:
            entry = self.entries.pop(ip, None)
            if entry is None:
                raise ValueError(f"{ip} is not on either list.")
            self.save()
            return entry

    def blocked(self):
        with self.lock:
            return {ip for ip, e in self.entries.items() if e["list"] == "block"}

    def classify(self, ip):
        with self.lock:
            entry = self.entries.get(ip)
            if entry is None:
                return {"status": "unknown", "label": ""}
            return {"status": "trusted" if entry["list"] == "allow" else "blocked", "label": entry["label"]}

    def advice(self, devices):
        """Rule-based notes about discovered devices versus the lists."""
        with self.lock:
            allow_count = sum(e["list"] == "allow" for e in self.entries.values())
            unknown = [d.ip for d in devices if d.ip not in self.entries]
        if not devices:
            return []
        if not allow_count:
            return ["Access control: no trusted devices yet. Add the devices you recognise to the allowlist so new ones stand out in discovery."]
        if unknown:
            shown = ", ".join(unknown[:8]) + (" ..." if len(unknown) > 8 else "")
            return [f"Access control: {len(unknown)} responding device(s) are not on your allowlist ({shown}). "
                    "Identify them in your router's client list; block unwanted devices on the router."]
        return ["Access control: every responding device in the latest discovery is on your allowlist."]
