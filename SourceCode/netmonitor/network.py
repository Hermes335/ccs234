"""Windows ICMP and bounded authorized IPv4 discovery.

IcmpSendEcho avoids parsing localized ping.exe text. The OS supplies integer
milliseconds; zero is preserved and described as below timer resolution.
"""
import ctypes
import ipaddress
import os
import queue
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .core import PingRun, Probe, timestamp, validate_scope, validate_target


def bounded_call(function, *args, timeout=2):
    """Bound UI-facing DNS waits; a timed-out OS resolver thread is daemonized."""
    results = queue.Queue(maxsize=1)
    def worker():
        try:
            results.put((True, function(*args)))
        except Exception as exc:
            results.put((False, exc))
    threading.Thread(target=worker, daemon=True).start()
    try:
        ok, result = results.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError("Name resolution timed out.") from None
    if not ok:
        raise result
    return result


def resolve_target(target):
    target = validate_target(target)
    try:
        return str(ipaddress.IPv4Address(target))
    except ipaddress.AddressValueError:
        return validate_target(bounded_call(socket.gethostbyname, target))


def reverse_name(ip):
    try:
        return bounded_call(socket.gethostbyaddr, ip, timeout=0.6)[0]
    except (OSError, TimeoutError):
        return ""


def local_interfaces():
    """Read local adapter metadata only; no socket connection or probe is sent."""
    import psutil
    result = []
    status = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name not in status or not status[name].isup:
            continue
        for item in addresses:
            if item.family == socket.AF_INET and item.netmask:
                ip = ipaddress.IPv4Address(item.address)
                if ip.is_loopback or ip.is_link_local:
                    continue
                network = ipaddress.IPv4Network(f"{ip}/{item.netmask}", strict=False)
                result.append({"adapter": name, "ip": str(ip), "netmask": item.netmask,
                               "network": str(network), "hostname": socket.gethostname()})
    return result


class IPOptions(ctypes.Structure):
    _fields_ = [("ttl", ctypes.c_ubyte), ("tos", ctypes.c_ubyte),
                ("flags", ctypes.c_ubyte), ("size", ctypes.c_ubyte), ("data", ctypes.c_void_p)]


class EchoReply(ctypes.Structure):
    _fields_ = [("address", ctypes.c_uint32), ("status", ctypes.c_uint32),
                ("rtt", ctypes.c_uint32), ("size", ctypes.c_ushort),
                ("reserved", ctypes.c_ushort), ("data", ctypes.c_void_p), ("options", IPOptions)]


def classify_reply(sequence, status, rtt=None):
    if status == 0:
        return Probe(sequence, "reply", float(rtt), "Windows ICMP RTT in whole ms; 0 means below timer resolution.")
    if status == 11010:
        return Probe(sequence, "timeout", detail="ICMP timeout (11010)")
    if status in {11002, 11003, 11004, 11005, 11013}:
        return Probe(sequence, "unreachable", detail=f"ICMP status {status}")
    return Probe(sequence, "error", detail=f"Windows ICMP error {status}; send/measurement not confirmed")


def windows_probe(ip, timeout_ms, sequence):
    if os.name != "nt":
        return Probe(sequence, "error", detail="Live ICMP transport requires Windows.")
    # Declare pointer widths explicitly for both 32-bit and 64-bit Python.
    api = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
    api.IcmpCreateFile.restype = ctypes.c_void_p
    api.IcmpCreateFile.argtypes = []
    api.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
    api.IcmpCloseHandle.restype = ctypes.c_int
    api.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                ctypes.c_ushort, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_uint32, ctypes.c_uint32]
    api.IcmpSendEcho.restype = ctypes.c_uint32
    handle = api.IcmpCreateFile()
    if handle == ctypes.c_void_p(-1).value or not handle:
        return Probe(sequence, "error", detail=f"Cannot open ICMP handle: {ctypes.get_last_error()}")
    try:
        payload = ctypes.create_string_buffer(b"CCS234 network monitor")
        reply = ctypes.create_string_buffer(ctypes.sizeof(EchoReply) + len(payload) + 8)
        destination = struct.unpack("=I", socket.inet_aton(ip))[0]
        received = api.IcmpSendEcho(handle, destination, payload, len(payload), None,
                                    reply, len(reply), timeout_ms)
        if not received:
            return classify_reply(sequence, ctypes.get_last_error())
        parsed = EchoReply.from_buffer(reply)
        return classify_reply(sequence, parsed.status, parsed.rtt)
    finally:
        api.IcmpCloseHandle(handle)


MAX_PACKETS = 50


def authorize_target(target, allowed_network, *, resolver=None, blocked=()):
    """Resolve a target and confirm it is a probe-able host inside the authorized subnet."""
    target = validate_target(target)
    ip = (resolver or resolve_target)(target)
    address = ipaddress.IPv4Address(validate_target(ip))
    if allowed_network is None or address not in ipaddress.IPv4Network(allowed_network):
        raise PermissionError("Resolved target is outside the authorized IPv4 subnet.")
    net = ipaddress.IPv4Network(allowed_network)
    if net.prefixlen < 31 and address in {net.network_address, net.broadcast_address}:
        raise ValueError("Network and broadcast addresses cannot be ping targets.")
    if str(address) in blocked:
        raise PermissionError(f"{address} is on the blocklist. Remove it from Access control to test it.")
    return target, str(address)


def ping(target, *, authorized=False, allowed_network=None, count=4, timeout_ms=800,
         transport=None, resolver=None, cancel=None, provenance="live", blocked=(),
         gap_ms=None, sleep=time.sleep):
    if not authorized:
        raise PermissionError("Confirm authorization for this target before testing.")
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_PACKETS:
        raise ValueError(f"Use 1-{MAX_PACKETS} packets per target.")
    if not isinstance(timeout_ms, int) or not 100 <= timeout_ms <= 2000:
        raise ValueError("Timeout must be 100-2000 ms.")
    target, address = authorize_target(target, allowed_network, resolver=resolver, blocked=blocked)
    # Longer tests pace their probes like ping.exe instead of sending back-to-back.
    gap = (200 if count > 4 else 0) if gap_ms is None else gap_ms
    run = PingRun(target, address, [], hostname=target if target != address else "",
                  provenance=provenance, requested_count=count)
    for sequence in range(1, count + 1):
        if cancel and cancel.is_set():
            run.cancelled = True
            break
        if sequence > 1 and gap:
            sleep(gap / 1000)
        try:
            probe = (transport or windows_probe)(address, timeout_ms, sequence)
        except (OSError, TimeoutError) as exc:
            probe = Probe(sequence, "error", detail=str(exc))
        run.probes.append(probe)
    return run


def _dword_ip(value):
    return socket.inet_ntoa(struct.pack("=I", value))


def _table(function_name, row_fields):
    """Call an iphlpapi Get*Table function and return its rows (no packets are sent)."""
    if os.name != "nt":
        return []
    api = ctypes.WinDLL("iphlpapi.dll")
    function = getattr(api, function_name)
    function.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.c_int]
    function.restype = ctypes.c_ulong
    size = ctypes.c_ulong(0)
    function(None, ctypes.byref(size), 0)
    for _ in range(3):  # The table can grow between calls.
        buffer = ctypes.create_string_buffer(size.value or 4)
        result = function(buffer, ctypes.byref(size), 0)
        if result == 0:
            break
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            return []
    else:
        return []

    class Row(ctypes.Structure):
        _fields_ = row_fields
    count = ctypes.c_uint32.from_buffer(buffer).value
    offset = ctypes.sizeof(ctypes.c_uint32)
    return [Row.from_buffer(buffer, offset + i * ctypes.sizeof(Row)) for i in range(count)]


def default_gateways():
    """IPv4 next hops of 0.0.0.0/0 routes, read from the local routing table."""
    rows = _table("GetIpForwardTable", [(name, ctypes.c_uint32) for name in (
        "dest", "mask", "policy", "next_hop", "if_index", "type", "proto", "age",
        "next_hop_as", "metric1", "metric2", "metric3", "metric4", "metric5")])
    hops = [(row.metric1, _dword_ip(row.next_hop)) for row in rows if row.dest == 0 and row.mask == 0]
    return [ip for _, ip in sorted(hops) if ip != "0.0.0.0"]


def gateway_for(network, gateways=None):
    net = ipaddress.IPv4Network(network)
    for ip in (default_gateways() if gateways is None else gateways):
        if ipaddress.IPv4Address(ip) in net:
            return ip
    return ""


def arp_table():
    """IP -> MAC from the local ARP cache. Reading it sends no packets."""
    rows = _table("GetIpNetTable", [("index", ctypes.c_uint32), ("length", ctypes.c_uint32),
                                    ("mac", ctypes.c_ubyte * 8), ("addr", ctypes.c_uint32),
                                    ("type", ctypes.c_uint32)])
    result = {}
    for row in rows:
        if row.type == 2 or row.length != 6:  # 2 = invalid entry
            continue
        mac = bytes(row.mac[:6])
        if mac == b"\0" * 6 or mac == b"\xff" * 6 or mac[0] & 1:  # empty, broadcast or multicast
            continue
        result[_dword_ip(row.addr)] = "-".join(f"{b:02X}" for b in mac)
    return result


@dataclass
class Discovery:
    network: str
    runs: list[PingRun] = field(default_factory=list)
    started_at: str = field(default_factory=timestamp)
    cancelled: bool = False
    provenance: str = "live"
    method: str = "ICMP echo; at most 4 packets per target"
    skipped: list[str] = field(default_factory=list)

    @property
    def devices(self):
        return [r for r in self.runs if any(p.status == "reply" for p in r.probes)]


def discover(cidr, *, authorized=False, local_network=None, transport=None,
             namer=None, cancel=None, provenance="live", progress=None, blocked=()):
    if not authorized:
        raise PermissionError("Confirm that you own or may test this subnet.")
    network = validate_scope(cidr)
    if local_network is None or not network.subnet_of(ipaddress.IPv4Network(local_network)):
        raise PermissionError("Discovery must stay inside the selected local adapter subnet.")
    result = Discovery(str(network), provenance=provenance)
    stop = cancel or threading.Event()
    # Eight concurrent bounded jobs, at most 256 candidate addresses.
    def scan(address):
        run = ping(str(address), authorized=True, allowed_network=str(network),
                   transport=transport, cancel=stop, provenance=provenance)
        if not stop.is_set() and any(p.status == "reply" for p in run.probes):
            run.hostname = (namer or reverse_name)(str(address))
        return run
    hosts = [a for a in network.hosts() if str(a) not in blocked]
    result.skipped = [str(a) for a in network.hosts() if str(a) in blocked]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(scan, address) for address in hosts}
        for future in as_completed(futures):
            run = future.result()
            if run.probes:
                result.runs.append(run)
            if progress:
                progress(len(result.runs), len(hosts))
    result.cancelled = stop.is_set()
    result.runs.sort(key=lambda r: ipaddress.IPv4Address(r.ip))
    return result
