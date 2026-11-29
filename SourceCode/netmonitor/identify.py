"""Best-effort device identification: brand, name, model and device type.

Sources, in order of trust:
  * MAC manufacturer (IEEE registry bundled in data/oui.tsv.gz; offline lookup).
  * mDNS reverse lookup sent to the device (UDP 5353): Apple and many smart devices
    answer with their own name, e.g. "Ralphs-iPhone.local".
  * NetBIOS node status (UDP 137): Windows PCs answer with their computer name.
  * UPnP/SSDP (UDP 1900 multicast, then the device's own description XML): TVs,
    media players and printers report a friendly name, maker and model.
Each query is one small packet per device inside the authorized subnet with a short
timeout. Many phones use a private (randomized) MAC address, which hides the brand;
those are reported as such rather than guessed.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gzip
import ipaddress
from pathlib import Path
import random
import re
import socket
import struct
import threading
import time
import urllib.request
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

OUI_FILE = Path(__file__).with_name("data") / "oui.tsv.gz"
_oui, _oui_lock = None, threading.Lock()
TIMEOUT = 0.8


# ----- MAC vendor --------------------------------------------------------------
def _load_oui():
    global _oui
    with _oui_lock:
        if _oui is None:
            table = {}
            try:
                with gzip.open(OUI_FILE, "rt", encoding="utf-8") as handle:
                    for line in handle:
                        if not line.startswith("#"):
                            prefix, _, name = line.rstrip("\n").partition("\t")
                            table[prefix] = name
            except OSError:
                pass
            _oui = table
    return _oui


def normalize_mac(mac):
    digits = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    return digits if len(digits) == 12 else ""


def is_private_mac(mac):
    """Locally administered bit set: a randomized/private address (phones, tablets, laptops)."""
    digits = normalize_mac(mac)
    return bool(digits) and bool(int(digits[:2], 16) & 0x02)


def vendor(mac):
    digits = normalize_mac(mac)
    if not digits or is_private_mac(digits):
        return ""
    return _load_oui().get(digits[:6], "")


# ----- DNS wire helpers ------------------------------------------------------------
def encode_name(name):
    out = b""
    for label in name.strip(".").split("."):
        raw = label.encode("utf-8")[:63]
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def read_name(data, offset, depth=0):
    """Return (name, next_offset) following DNS compression pointers safely."""
    labels, jumped, next_offset = [], False, None
    for _ in range(128):
        if offset >= len(data):
            raise ValueError("truncated name")
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data) or depth > 10:
                raise ValueError("bad pointer")
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if not jumped:
                next_offset = offset + 2
            jumped, offset, depth = True, pointer, depth + 1
            continue
        if length == 0:
            return ".".join(labels), (next_offset if jumped else offset + 1)
        labels.append(data[offset + 1:offset + 1 + length].decode("utf-8", "replace"))
        offset += 1 + length
    raise ValueError("name too long")


def reverse_name(ip):
    return ".".join(reversed(ip.split("."))) + ".in-addr.arpa"


def udp_query(ip, port, payload, timeout=TIMEOUT, sender=None):
    """Send one datagram and return the first reply from that address (or None)."""
    if sender:
        return sender(ip, port, payload)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.sendto(payload, (ip, port))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data, addr = sock.recvfrom(4096)
            if addr[0] == ip:
                return data
    except OSError:
        return None
    finally:
        sock.close()
    return None


def mdns_name(ip, sender=None):
    """Legacy-unicast mDNS PTR query for the device's own reverse name."""
    qid = random.randint(1, 0xFFFF)
    packet = struct.pack("!HHHHHH", qid, 0, 1, 0, 0, 0) + encode_name(reverse_name(ip)) + struct.pack("!HH", 12, 1)
    data = udp_query(ip, 5353, packet, sender=sender)
    if not data or len(data) < 12:
        return ""
    try:
        _, _, qd, an, _, _ = struct.unpack("!HHHHHH", data[:12])
        offset = 12
        for _ in range(qd):
            _, offset = read_name(data, offset)
            offset += 4
        for _ in range(an):
            _, offset = read_name(data, offset)
            rtype, _, _, rdlen = struct.unpack("!HHIH", data[offset:offset + 10])
            offset += 10
            if rtype == 12:
                name, _ = read_name(data, offset)
                return clean_name(re.sub(r"\.local\.?$", "", name, flags=re.I))
            offset += rdlen
    except (ValueError, struct.error):
        return ""
    return ""


def netbios_name(ip, sender=None):
    """NetBIOS node-status query; returns the machine's unique workstation name."""
    encoded = b"".join(bytes([0x41 + (b >> 4), 0x41 + (b & 0x0F)]) for b in b"*" + b"\0" * 15)
    packet = struct.pack("!HHHHHH", random.randint(1, 0xFFFF), 0, 1, 0, 0, 0) + b"\x20" + encoded + b"\0" + struct.pack("!HH", 0x21, 1)
    data = udp_query(ip, 137, packet, sender=sender)
    try:
        if not data or len(data) < 57:
            return ""
        offset = 12
        offset += 34 if data[offset] == 0x20 else 2  # answer name (full or pointer)
        offset += 10                                  # type, class, ttl, rdlength
        count = data[offset]
        offset += 1
        for i in range(count):
            entry = data[offset + i * 18: offset + i * 18 + 18]
            if len(entry) < 18:
                break
            name, suffix, flags = entry[:15].decode("ascii", "replace").strip(), entry[15], entry[16]
            if suffix == 0x00 and not flags & 0x80 and name:  # unique workstation name
                return clean_name(name)
    except (IndexError, struct.error):
        return ""
    return ""


# ----- UPnP / SSDP -------------------------------------------------------------------
MAX_XML = 64 * 1024


def ssdp_search(local_ip, network, wait=2.0):
    """One M-SEARCH from the adapter; returns {ip: location} for responders in the subnet."""
    net = ipaddress.IPv4Network(network)
    message = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
               "MX: 1\r\nST: upnp:rootdevice\r\n\r\n").encode()
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.bind((local_ip, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # never leaves the LAN
        sock.settimeout(0.3)
        sock.sendto(message, ("239.255.255.250", 1900))
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            if ipaddress.IPv4Address(addr[0]) not in net:
                continue
            match = re.search(rb"(?im)^location:\s*(\S+)", data)
            if match and addr[0] not in found:
                found[addr[0]] = match.group(1).decode("ascii", "replace")
    except OSError:
        pass
    finally:
        sock.close()
    return found


def upnp_description(ip, location, opener=None):
    """Fetch the device's own description XML (same host only, size-capped, no DTDs)."""
    parts = urlsplit(location)
    if parts.scheme != "http" or parts.hostname != ip:
        return {}
    try:
        with (opener or urllib.request.urlopen)(location, timeout=1.5) as response:
            body = response.read(MAX_XML + 1)
    except (OSError, ValueError):
        return {}
    if len(body) > MAX_XML or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        return {}
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return {}
    def find(tag):
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == tag and el.text:
                return clean_name(el.text)
        return ""
    return {"friendly": find("friendlyName"), "maker": find("manufacturer"),
            "model": find("modelName") or find("modelNumber"), "type": find("deviceType")}


# ----- classification ------------------------------------------------------------------
def clean_name(value):
    value = re.sub(r"[\x00-\x1f\x7f]", "", str(value)).strip()
    return value[:60]


PHONE_BRANDS = {"Apple", "Samsung", "Xiaomi", "Huawei", "Honor", "OPPO", "vivo", "realme", "OnePlus", "Motorola",
                "Nokia", "Google", "Transsion (Tecno/Infinix/itel)", "ZTE", "Sony"}
WIFI_MODULES = {"AzureWave", "Intel", "Realtek", "Lite-On", "Murata", "Qualcomm", "Broadcom", "MediaTek"}
NETWORK_BRANDS = {"TP-Link", "Fiberhome", "Tenda", "Mercusys", "Netgear", "D-Link", "Ubiquiti", "Cisco", "Huawei"}
KIND_LABEL = {"router": "Router", "phone": "Phone", "tablet": "Tablet", "computer": "Computer", "tv": "TV / media",
              "printer": "Printer", "speaker": "Smart speaker", "iot": "Smart device", "network": "Network device",
              "console": "Game console", "unknown": "Device"}


def classify(name, maker, model, upnp_type, private, is_router):
    """Return (kind, certain). `certain` is False when the kind is inferred from the brand only."""
    text = " ".join([name, model, upnp_type]).lower()
    if is_router:
        return "router", True
    rules = [("tablet", r"ipad|galaxy[- ]?tab|\btab\b|kindle|fire[- ]?hd"),
             ("phone", r"iphone|android|galaxy|\bsm-[a-z]|pixel|redmi|\bmi[- ]\d|oneplus|honor|oppo|vivo|realme|huawei|nokia"),
             ("computer", r"macbook|imac|mac-?mini|\bmac\b|desktop-|laptop-|\bpc\b|windows|thinkpad|surface"),
             ("tv", r"\btv\b|television|mediarenderer|chromecast|roku|fire ?tv|apple ?tv|bravia|androidtv|smarttv"),
             ("printer", r"printer|epson|canon|brother|laserjet|deskjet|officejet"),
             ("speaker", r"echo|alexa|google ?home|nest|homepod|sonos|speaker"),
             ("console", r"playstation|xbox|nintendo|switch"),
             ("iot", r"\besp|espressif|tuya|shelly|tapo|kasa|plug|bulb|camera|cam\b|doorbell|sensor"),
             ("network", r"router|extender|repeater|deco|mesh|access ?point|\bap\b")]
    for kind, pattern in rules:
        if re.search(pattern, text):
            return kind, True
    if maker in PHONE_BRANDS and maker not in {"Sony", "Google"}:
        return "phone", False
    if maker in WIFI_MODULES:
        return "computer", False
    if maker in NETWORK_BRANDS:
        return "network", False
    if maker == "Espressif (IoT)":
        return "iot", False
    if private:
        return "phone", False  # private addresses are used mainly by phones and tablets
    return "unknown", False


def describe(ip, mac, *, gateway="", mdns="", netbios="", upnp=None, hostname=""):
    upnp = upnp or {}
    private = is_private_mac(mac)
    maker = vendor(mac) or upnp.get("maker", "")
    name = mdns or netbios or upnp.get("friendly", "") or ("" if not hostname or hostname == ip else hostname.split(".")[0])
    kind, certain = classify(name, maker, upnp.get("model", ""), upnp.get("type", ""), private, ip == gateway)
    label = KIND_LABEL[kind] + ("" if certain else " (likely)")
    if kind == "phone" and not certain and private and not maker:
        label = "Phone or tablet (likely)"
    generic = re.fullmatch(r"(?i)android(-[0-9a-f]+)?|localhost|unknown", name or "")
    if name and generic:
        display = "Android phone" if name.lower().startswith("android") else (f"{maker} device" if maker else "Unidentified device")
    elif name:
        display = name
    elif maker:
        display = f"{maker} {KIND_LABEL[kind].lower()}" if kind != "unknown" else f"{maker} device"
    elif private:
        display = "Private-MAC device"
    else:
        display = "Unidentified device"
    sources = [s for s, v in (("mDNS", mdns), ("NetBIOS", netbios), ("UPnP", upnp.get("friendly") or upnp.get("model")),
                              ("DNS", hostname and hostname != ip), ("MAC registry", vendor(mac))) if v]
    return {"display": display, "name": name, "vendor": maker, "model": upnp.get("model", ""),
            "kind": kind, "kind_label": label, "private_mac": private, "sources": sources}


def identify(devices, *, local_ip, network, gateway="", cancel=None, progress=None,
             mdns=mdns_name, netbios=netbios_name, ssdp=ssdp_search, describe_upnp=upnp_description):
    """devices: list of (ip, mac, hostname). Returns {ip: description}."""
    stop = cancel or threading.Event()
    upnp_locations = {}
    ssdp_thread = threading.Thread(target=lambda: upnp_locations.update(ssdp(local_ip, network)), daemon=True)
    ssdp_thread.start()

    names = {}
    def probe(item):
        ip = item[0]
        if stop.is_set():
            return ip, "", ""
        return ip, mdns(ip), netbios(ip)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for done, (ip, m, n) in enumerate(pool.map(probe, devices), 1):
            names[ip] = (m, n)
            if progress:
                progress(done, len(devices))
    ssdp_thread.join(3)
    upnp = {}
    if not stop.is_set():
        with ThreadPoolExecutor(max_workers=4) as pool:
            for ip, info in zip(upnp_locations, pool.map(lambda kv: describe_upnp(*kv), upnp_locations.items())):
                upnp[ip] = info
    return {ip: describe(ip, mac, gateway=gateway, mdns=names.get(ip, ("", ""))[0], netbios=names.get(ip, ("", ""))[1],
                         upnp=upnp.get(ip), hostname=hostname)
            for ip, mac, hostname in devices}
