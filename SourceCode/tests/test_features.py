import json
import threading
from http.client import HTTPConnection

import pytest
from netmonitor import gui
from netmonitor.access import AccessList
from netmonitor.auth import AdminAuth
from netmonitor.core import PingRun, Probe, statistics
from netmonitor.firewall import Firewall
from netmonitor.insights import as_text, build
from netmonitor.monitor import Monitor, MonitorManager, health
from netmonitor.network import ping


# ----- statistics ----------------------------------------------------------
def test_minimum_and_jitter():
    s = statistics([Probe(1, "reply", 10), Probe(2, "reply", 30), Probe(3, "timeout"), Probe(4, "reply", 20)])
    assert s["minimum_ms"] == 10 and s["jitter_ms"] == 15  # |30-10|, |20-30| -> mean 15
    assert statistics([Probe(1, "reply", 5)])["jitter_ms"] is None


def test_long_ping_is_paced():
    gaps = []
    run = ping("192.168.2.1", authorized=True, allowed_network="192.168.2.0/24", count=20,
               transport=lambda ip, t, seq: Probe(seq, "reply", 1), sleep=gaps.append)
    assert len(run.probes) == 20 and gaps == [0.2] * 19


# ----- auth ----------------------------------------------------------------
class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_setup_login_and_hash_only_storage(tmp_path):
    path = tmp_path / "admin.json"
    auth = AdminAuth(path)
    assert not auth.configured()
    token = auth.setup("ralph", "correct horse")
    assert auth.check(token) and auth.configured()
    stored = path.read_text(encoding="utf-8")
    assert "correct horse" not in stored and json.loads(stored)["iterations"] >= 100_000
    with pytest.raises(PermissionError):
        auth.setup("other", "another password")  # only one administrator
    assert auth.check(auth.login("RALPH", "correct horse"))
    with pytest.raises(PermissionError):
        auth.login("ralph", "wrong password")


@pytest.mark.parametrize("user,password", [("ab", "longenough"), ("ralph", "short"), ("ralph", "Ralph"), ("bad name", "longenough")])
def test_weak_credentials_rejected(tmp_path, user, password):
    with pytest.raises(ValueError):
        AdminAuth(tmp_path / "a.json").setup(user, password)


def test_lockout_and_idle_expiry(tmp_path):
    clock = Clock()
    auth = AdminAuth(tmp_path / "a.json", clock=clock)
    token = auth.setup("ralph", "correct horse")
    for _ in range(5):
        with pytest.raises(PermissionError):
            auth.login("ralph", "nope nope")
    with pytest.raises(PermissionError, match="Too many"):
        auth.login("ralph", "correct horse")
    clock.now += 31
    assert auth.login("ralph", "correct horse")
    clock.now += 31 * 60
    assert not auth.check(token)


def test_logout_and_password_change(tmp_path):
    auth = AdminAuth(tmp_path / "a.json")
    token = auth.setup("ralph", "correct horse")
    other = auth.login("ralph", "correct horse")
    with pytest.raises(PermissionError):
        auth.change_password(token, "wrong", "brand new pass")
    auth.change_password(token, "correct horse", "brand new pass")
    assert auth.check(token) and not auth.check(other)
    assert auth.login("ralph", "brand new pass")
    auth.logout(token)
    assert not auth.check(token)


# ----- monitor ---------------------------------------------------------------
def scripted(results):
    values = iter(results)
    def transport(ip, timeout, seq):
        value = next(values)
        return Probe(seq, "reply", value) if value is not None else Probe(seq, "timeout")
    return transport


def test_monitor_jitter_loss_and_series():
    t = [0.0]
    m = Monitor("192.168.1.5", "192.168.1.5", 1000, scripted([10, 20, None, 12]), clock=lambda: t[0])
    for _ in range(4):
        t[0] += 1
        m.tick()
    s = m.summary()
    assert s["samples"] == 4 and s["received"] == 3 and s["loss_percent"] == 25
    assert s["minimum_ms"] == 10 and s["maximum_ms"] == 20
    # RFC 3550: J = 10 after the first delta, then J += (|12-20| - J) / 16
    assert s["jitter_ms"] == pytest.approx(10 + (8 - 10) / 16)
    series = m.series()
    assert [r[1] for r in series] == [10, 20, None, 12] and series[2][3] == "lost"
    assert m.series(since_ms=series[1][0]) == series[2:]


def test_monitor_stops_when_blocked_or_time_cap():
    t = [0.0]
    m = Monitor("192.168.1.5", "x", 1000, scripted([1] * 5), is_blocked=lambda ip: True, clock=lambda: t[0])
    assert m.tick() is False and "blocklist" in m.stopped_reason
    m = Monitor("192.168.1.5", "x", 1000, scripted([1] * 5), clock=lambda: t[0], max_duration=10)
    t[0] = 11
    assert m.tick() is False and "safety limit" in m.stopped_reason


def test_monitor_runs_until_stopped():
    m = Monitor("192.168.1.5", "x", 1000, lambda ip, t, s: Probe(s, "reply", 1), sleep=lambda s: None)
    manager = MonitorManager()
    manager.start(m)
    with pytest.raises(ValueError, match="already"):
        manager.start(Monitor("192.168.1.5", "x", 1000, lambda *a: Probe(1, "reply", 1)))
    while m.summary()["samples"] < 50:
        pass
    manager.stop("192.168.1.5")
    m.thread.join(2)
    assert not m.running and m.summary()["samples"] >= 50


@pytest.mark.parametrize("loss,jitter,avg,expected", [(0, 2, 5, "good"), (1, 2, 5, "fair"), (6, 2, 5, "poor"),
                                                     (0, 35, 5, "poor"), (100, None, None, "down")])
def test_health_labels(loss, jitter, avg, expected):
    assert health(loss, jitter, avg, 10) == expected


def test_interval_validated():
    with pytest.raises(ValueError):
        Monitor("192.168.1.5", "x", 10, lambda *a: None)


# ----- action items ----------------------------------------------------------
def test_action_items_have_fix_buttons():
    device = {"ip": "192.168.1.9", "hostname": "", "mac": "AA-BB-CC-DD-EE-FF", "statistics": {}}
    latest = PingRun("192.168.1.9", "192.168.1.9", [Probe(1, "timeout"), Probe(2, "timeout")])
    items = build(interfaces=[{"ip": "x"}], discovery={"devices": [device]}, latest=latest, monitors=[],
                  access_entries=[{"ip": "192.168.1.1", "list": "allow", "firewall": False, "rule_present": False}],
                  gateway="192.168.1.1", firewall_admin=False)
    assert items[0]["severity"] == "critical"
    kinds = {a["kind"] for i in items for a in i["actions"]}
    assert {"monitor", "retest", "trust", "disconnect"} <= kinds
    unknown = next(i for i in items if i["title"].startswith("Unknown device"))
    assert all(a["admin"] for a in unknown["actions"] if a["kind"] in {"trust", "block", "disconnect"})
    text = "\n".join(as_text(items))
    assert "What to do:" in text and "Buttons in the app" in text


def test_every_item_has_plain_fix_and_one_primary_button():
    device = {"ip": "192.168.1.9", "hostname": "", "mac": "", "statistics": {}}
    latest = PingRun("192.168.1.9", "192.168.1.9", [Probe(1, "reply", 150), Probe(2, "timeout")])
    items = build(interfaces=[], discovery={"devices": [device]}, latest=latest, monitors=[], access_entries=[],
                  gateway="192.168.1.1", firewall_admin=False)
    for i in items:
        assert i["fix"] and i["label"] and sum(a["primary"] for a in i["actions"]) == 1
    unknown = next(i for i in items if i["key"] == "unknown-192.168.1.9")
    assert unknown["actions"][0]["kind"] == "trust" and unknown["actions"][0]["primary"]


def test_router_items_use_router_when_supported():
    device = {"ip": "192.168.1.9", "hostname": "", "mac": "AA-BB-CC-DD-EE-FF", "statistics": {}}
    router = {"supported": True, "blocks": [{"mac": "AA:BB:CC:DD:EE:01", "label": "Tablet", "on_router": False}]}
    items = build(interfaces=[{"ip": "x"}], discovery={"devices": [device]}, latest=None, monitors=[],
                  access_entries=[], gateway="192.168.1.1", firewall_admin=False, router=router)
    kinds = {a["kind"] for i in items for a in i["actions"]}
    assert "router-block" in kinds and "disconnect" not in kinds
    missing = next(i for i in items if i["key"] == "router-missing")
    assert "Tablet" in missing["detail"] and missing["actions"][0]["kind"] == "router-reapply"


def test_all_clear_item():
    items = build(interfaces=[{"ip": "x"}], discovery={"devices": []}, latest=None, monitors=[],
                  access_entries=[], gateway="", firewall_admin=False)
    assert items[-1]["severity"] == "good"


# ----- HTTP admin gate ----------------------------------------------------------
@pytest.fixture
def server(tmp_path, monkeypatch):
    service = gui.MonitorService(access=AccessList(tmp_path / "access.json"), auth=AdminAuth(tmp_path / "admin.json"),
                                 firewall=Firewall(lambda s: (0, "", ""), admin_check=lambda: False),
                                 transport=lambda ip, t, s: Probe(s, "reply", 1))
    monkeypatch.setattr(gui, "SERVICE", service)
    httpd = gui.LocalServer(("127.0.0.1", 0), gui.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def call(httpd, path, body=None, cookie=""):
    host, port = httpd.server_address
    conn = HTTPConnection(host, port, timeout=5)
    headers = {"Host": f"{host}:{port}", "Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    conn.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, headers)
    response = conn.getresponse()
    data = json.loads(response.read() or b"{}")
    return response.status, data, response.getheader("Set-Cookie") or ""


def test_trust_and_block_require_admin_login(server):
    status, data, _ = call(server, "/api/access/set", {"ip": "192.168.1.9", "list": "allow"})
    assert status == 401
    status, data, cookie = call(server, "/api/auth/setup", {"username": "ralph", "password": "correct horse"})
    assert status == 202 and data["auth"]["admin"] and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    session = cookie.split(";")[0]
    status, data, _ = call(server, "/api/access/set", {"ip": "192.168.1.9", "list": "allow"}, cookie=session)
    assert status == 202 and data["access"]["entries"][0]["ip"] == "192.168.1.9"
    status, data, _ = call(server, "/api/auth/logout", {}, cookie=session)
    assert not data["auth"]["admin"]
    assert call(server, "/api/access/remove", {"ip": "192.168.1.9"}, cookie=session)[0] == 401


def test_state_exposes_map_monitors_and_actions(server):
    status, data, _ = call(server, "/api/state")
    assert status == 200 and {"map", "monitors", "action_items", "auth"} <= data.keys()
    assert data["auth"] == {"configured": False, "admin": False, "username": ""}
