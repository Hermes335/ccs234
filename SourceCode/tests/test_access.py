import json
import pytest
from netmonitor.access import AccessList, validate_ip
from netmonitor.core import PingRun, Probe
from netmonitor.firewall import Firewall
from netmonitor.network import discover, ping


def reply(ip, timeout_ms, sequence):
    return Probe(sequence, "reply", 3)


@pytest.mark.parametrize("value", ["127.0.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "printer.local", "10.0.0.0/24", ""])
def test_rejects_non_unicast_or_non_ip(value):
    with pytest.raises(ValueError):
        validate_ip(value)


def test_lists_persist_and_address_is_on_one_list(tmp_path):
    path = tmp_path / "access.json"
    lists = AccessList(path)
    lists.set("192.168.1.20", "allow", "  Living   room TV ")
    lists.set("192.168.1.20", "block", "TV", firewall=True)
    reloaded = AccessList(path)
    assert reloaded.items() == [{**lists.get("192.168.1.20")}]
    assert reloaded.get("192.168.1.20")["list"] == "block"
    assert reloaded.get("192.168.1.20")["firewall"] is True
    assert reloaded.blocked() == {"192.168.1.20"}
    assert reloaded.classify("192.168.1.20") == {"status": "blocked", "label": "TV"}
    assert reloaded.classify("192.168.1.21")["status"] == "unknown"


def test_allowlist_never_records_firewall_flag(tmp_path):
    entry = AccessList(tmp_path / "a.json").set("192.168.1.5", "allow", firewall=True)
    assert entry["firewall"] is False


def test_corrupt_file_is_reported_not_overwritten(tmp_path):
    path = tmp_path / "access.json"
    path.write_text("{not json", encoding="utf-8")
    lists = AccessList(path)
    assert lists.items() == [] and "Could not read" in lists.load_error
    assert path.read_text(encoding="utf-8") == "{not json"


def test_remove_and_unknown_remove(tmp_path):
    lists = AccessList(tmp_path / "a.json")
    lists.set("192.168.1.5", "allow")
    lists.remove("192.168.1.5")
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))["entries"] == []
    with pytest.raises(ValueError):
        lists.remove("192.168.1.5")


def test_advice_flags_unknown_devices(tmp_path):
    lists = AccessList(tmp_path / "a.json")
    devices = [PingRun(ip, ip, [Probe(1, "reply", 1)]) for ip in ("192.168.1.1", "192.168.1.9")]
    assert "no trusted devices" in lists.advice(devices)[0]
    lists.set("192.168.1.1", "allow")
    assert "1 responding device(s)" in lists.advice(devices)[0] and "192.168.1.9" in lists.advice(devices)[0]
    lists.set("192.168.1.9", "allow")
    assert "every responding device" in lists.advice(devices)[0]
    assert lists.advice([]) == []


def test_ping_refuses_blocklisted_target():
    with pytest.raises(PermissionError, match="blocklist"):
        ping("192.168.1.5", authorized=True, allowed_network="192.168.1.0/24",
             transport=reply, blocked={"192.168.1.5"})


def test_discovery_skips_blocklisted_hosts():
    sent = []
    def transport(ip, timeout_ms, sequence):
        sent.append(ip)
        return Probe(sequence, "reply", 1)
    result = discover("192.168.1.0/30", authorized=True, local_network="192.168.1.0/24",
                      transport=transport, namer=lambda ip: "", blocked={"192.168.1.2"})
    assert "192.168.1.2" not in sent and result.skipped == ["192.168.1.2"]
    assert [r.ip for r in result.runs] == ["192.168.1.1"]


class FakeShell:
    def __init__(self, out="", code=0):
        self.scripts, self.out, self.code = [], out, code

    def __call__(self, script):
        self.scripts.append(script)
        return self.code, self.out, "Access is denied." if self.code else ""


def test_firewall_requires_admin_before_running_anything():
    shell = FakeShell()
    with pytest.raises(PermissionError, match="administrator"):
        Firewall(shell, admin_check=lambda: False).block("192.168.1.5")
    assert shell.scripts == []


def test_firewall_block_creates_in_and_out_rules_in_group():
    shell = FakeShell()
    Firewall(shell, admin_check=lambda: True).block("192.168.1.5")
    script = shell.scripts[0]
    assert "-Direction Inbound" in script and "-Direction Outbound" in script
    assert script.count("-RemoteAddress 192.168.1.5 ") == 2 and "-Action Block" in script
    assert "$g = 'CCS234 Network Monitor'" in script and "-Action Allow" not in script


def test_firewall_rejects_injection_before_shell():
    shell = FakeShell()
    with pytest.raises(ValueError):
        Firewall(shell, admin_check=lambda: True).block("1.2.3.4'; Remove-NetFirewallRule -All; '")
    assert shell.scripts == []


def test_firewall_rules_parsed_from_own_names_only():
    out = "CCS234 Block 192.168.1.5 (In)\nCCS234 Block 192.168.1.5 (Out)\nCCS234 Block 10.0.0.9 (In)\nSomething else\n"
    assert Firewall(FakeShell(out), admin_check=lambda: False).rules() == ["10.0.0.9", "192.168.1.5"]


def test_firewall_failure_is_reported():
    with pytest.raises(RuntimeError, match="Access is denied"):
        Firewall(FakeShell(code=1), admin_check=lambda: True).unblock("192.168.1.5")
