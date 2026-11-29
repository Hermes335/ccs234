import struct

import pytest
from netmonitor import gui
from netmonitor.access import AccessList, DeviceNames
from netmonitor.auth import AdminAuth
from netmonitor.core import PingRun, Probe
from netmonitor.firewall import Firewall
from netmonitor.identify import (describe, encode_name, identify, is_private_mac, mdns_name, netbios_name,
                                 reverse_name, upnp_description, vendor)
from netmonitor.network import Discovery


def test_vendor_from_bundled_registry():
    assert vendor("EC-E6-A2-D7-12-D0") == "Fiberhome"
    assert vendor("cc:62:00:11:93:d4") == "Honor"
    assert vendor("") == ""


@pytest.mark.parametrize("mac,private", [("06-79-FA-D4-C2-79", True), ("A6-9F-6B-B6-A9-B7", True),
                                         ("58-04-4F-A6-3C-75", False), ("bad", False)])
def test_private_mac_detection(mac, private):
    assert is_private_mac(mac) is private
    if private:
        assert vendor(mac) == ""  # a randomized address carries no brand


def mdns_reply(ip, name):
    answer = encode_name(reverse_name(ip)) + struct.pack("!HHIH", 12, 1, 120, len(encode_name(name))) + encode_name(name)
    return struct.pack("!HHHHHH", 1, 0x8400, 0, 1, 0, 0) + answer


def test_mdns_name_parsed_and_local_suffix_removed():
    assert mdns_name("192.168.1.5", sender=lambda ip, port, p: mdns_reply(ip, "Ralphs-iPhone.local")) == "Ralphs-iPhone"
    assert mdns_name("192.168.1.5", sender=lambda *a: None) == ""
    assert mdns_name("192.168.1.5", sender=lambda *a: b"\x00" * 15) == ""  # malformed is ignored


def test_netbios_workstation_name():
    entry = b"DESKTOP-ABC123".ljust(15) + b"\x00" + b"\x04\x00"
    group = b"WORKGROUP".ljust(15) + b"\x00" + b"\x84\x00"
    reply = (struct.pack("!HHHHHH", 1, 0x8400, 0, 1, 0, 0) + b"\x20" + b"A" * 32 + b"\x00"
             + struct.pack("!HHIH", 0x21, 1, 0, 1 + 36) + bytes([2]) + group + entry)
    assert netbios_name("192.168.1.9", sender=lambda *a: reply) == "DESKTOP-ABC123"


class Body:
    def __init__(self, data):
        self.data = data
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def read(self, n):
        return self.data[:n]


def test_upnp_description_and_safety():
    xml = (b'<root xmlns="urn:schemas-upnp-org:device-1-0"><device><friendlyName>Living Room TV</friendlyName>'
           b'<manufacturer>Samsung Electronics</manufacturer><modelName>QA55Q60</modelName>'
           b'<deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType></device></root>')
    info = upnp_description("192.168.1.30", "http://192.168.1.30:7676/desc.xml", opener=lambda *a, **k: Body(xml))
    assert info["friendly"] == "Living Room TV" and info["model"] == "QA55Q60"
    # Another host, DTDs and HTTPS-less schemes are refused before parsing.
    assert upnp_description("192.168.1.30", "http://10.0.0.1/desc.xml", opener=lambda *a, **k: Body(xml)) == {}
    evil = b'<!DOCTYPE x [<!ENTITY a "aaaa">]><root>&a;</root>'
    assert upnp_description("192.168.1.30", "http://192.168.1.30/d.xml", opener=lambda *a, **k: Body(evil)) == {}


@pytest.mark.parametrize("kwargs,display,kind", [
    ({"mac": "CC-62-00-11-93-D4"}, "Honor phone", "phone"),
    ({"mac": "06-79-FA-D4-C2-79"}, "Private-MAC device", "phone"),
    ({"mac": "2E-2C-FF-85-55-B9", "mdns": "Android"}, "Android phone", "phone"),
    ({"mac": "06-79-FA-D4-C2-79", "mdns": "Ralphs-iPhone"}, "Ralphs-iPhone", "phone"),
    ({"mac": "F0-68-E3-C9-A0-C0", "netbios": "DESKTOP-ABC123"}, "DESKTOP-ABC123", "computer"),
    ({"mac": "", "upnp": {"friendly": "Living Room TV", "type": "MediaRenderer"}}, "Living Room TV", "tv"),
])
def test_describe(kwargs, display, kind):
    mac = kwargs.pop("mac")
    info = describe("192.168.1.5", mac, **kwargs)
    assert info["display"] == display and info["kind"] == kind


def test_router_and_likely_labels():
    assert describe("192.168.1.1", "EC-E6-A2-D7-12-D0", gateway="192.168.1.1")["kind_label"] == "Router"
    assert describe("192.168.1.5", "06-79-FA-D4-C2-79")["kind_label"] == "Phone or tablet (likely)"


def test_identify_runs_every_source_once_per_device():
    calls = []
    result = identify([("192.168.1.5", "CC-62-00-11-93-D4", ""), ("192.168.1.6", "", "")],
                      local_ip="192.168.1.2", network="192.168.1.0/24",
                      mdns=lambda ip: calls.append(("m", ip)) or "", netbios=lambda ip: calls.append(("n", ip)) or "",
                      ssdp=lambda *a: {}, describe_upnp=lambda *a: {})
    assert sorted(calls) == [("m", "192.168.1.5"), ("m", "192.168.1.6"), ("n", "192.168.1.5"), ("n", "192.168.1.6")]
    assert result["192.168.1.5"]["display"] == "Honor phone"


def test_device_names_follow_mac(tmp_path):
    names = DeviceNames(tmp_path / "n.json")
    names.set("192.168.1.5", "CC-62-00-11-93-D4", "Mom's phone")
    assert DeviceNames(tmp_path / "n.json").get("192.168.1.77", "cc-62-00-11-93-d4") == "Mom's phone"
    names.set("192.168.1.5", "CC-62-00-11-93-D4", "")
    assert names.get("192.168.1.5", "CC-62-00-11-93-D4") == ""


# ----- service: bulk, rename, blocked devices stay visible ----------------------------------------
@pytest.fixture
def service(tmp_path):
    shell_calls = []
    svc = gui.MonitorService(access=AccessList(tmp_path / "a.json"), auth=AdminAuth(tmp_path / "admin.json"),
                             names=DeviceNames(tmp_path / "n.json"),
                             firewall=Firewall(lambda s: shell_calls.append(s) or (0, "", ""), admin_check=lambda: True),
                             transport=lambda ip, t, s: Probe(s, "reply", 1))
    svc.interfaces = [{"adapter": "Wi-Fi", "ip": "192.168.1.2", "network": "192.168.1.0/24", "hostname": "PC", "gateway": "192.168.1.1"}]
    svc.selected, svc.authorized = 0, True
    svc.macs = {"192.168.1.5": "CC-62-00-11-93-D4"}
    svc.discovery = Discovery("192.168.1.0/24", [PingRun(ip, ip, [Probe(1, "reply", 1)]) for ip in ("192.168.1.1", "192.168.1.5", "192.168.1.6")])
    svc.shell_calls = shell_calls
    return svc


def test_bulk_block_skips_router_and_self_and_batches_firewall(service):
    result = service.access_bulk({"action": "block", "ips": ["192.168.1.5", "192.168.1.6", "192.168.1.1", "192.168.1.2"], "firewall": True})
    assert result["done"] == ["192.168.1.5", "192.168.1.6"]
    assert {s["ip"] for s in result["skipped"]} == {"192.168.1.1", "192.168.1.2"}
    block_scripts = [s for s in service.shell_calls if "New-NetFirewallRule" in s]
    assert len(block_scripts) == 1 and block_scripts[0].count("-Direction Inbound") == 2
    assert service.access.get("192.168.1.5")["label"] == "Honor phone"  # identified name becomes the label


def test_blocked_devices_stay_on_map_and_can_be_unblocked(service):
    service.access_bulk({"action": "block", "ips": ["192.168.1.9"]})
    nodes = {n["ip"]: n for n in service.state()["map"]["nodes"]}
    assert nodes["192.168.1.9"]["access"]["status"] == "blocked"
    result = service.access_bulk({"action": "unblock", "ips": ["192.168.1.9", "192.168.1.6"]})
    assert result["done"] == ["192.168.1.9"] and result["skipped"] == [{"ip": "192.168.1.6", "reason": "not blocked"}]
    assert service.access.get("192.168.1.9") is None


def test_bulk_trust_and_validation(service):
    assert service.access_bulk({"action": "allow", "ips": ["192.168.1.5", "192.168.1.6"]})["done"] == ["192.168.1.5", "192.168.1.6"]
    with pytest.raises(ValueError):
        service.access_bulk({"action": "delete", "ips": ["192.168.1.5"]})
    with pytest.raises(ValueError):
        service.access_bulk({"action": "allow", "ips": []})


def test_rename_overrides_detected_name(service):
    service.rename_device({"ip": "192.168.1.5", "name": "Ralph's Honor"})
    device = next(d for d in service.state()["discovery"]["devices"] if d["ip"] == "192.168.1.5")
    assert device["identity"]["display"] == "Ralph's Honor" and device["identity"]["custom"]
