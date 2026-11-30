import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from netmonitor import aes, gui
from netmonitor.access import AccessList
from netmonitor.auth import AdminAuth
from netmonitor.core import Probe
from netmonitor.firewall import Firewall
from netmonitor.router import (FiberhomeDriver, ManualDriver, RouterAuthError, RouterControl, RouterSafetyError,
                               RouterUnsupported, normalize_mac)

PASSWORD = "router-secret-123"


class FakeFiberhome:
    """Speaks the HG6143D1 web API: one-time tokens, AES-CBC bodies, 418 when logged out."""
    IV = bytes(range(112, 128))

    def __init__(self, mode="black", entries=(), hosts=()):
        self.mode, self.enable = mode, "1"
        self.entries = [{"child_node_idx": str(i + 1), "MAC": m, "Enable": "1", "TimeStart": "00:00", "TimeStop": "23:59"}
                        for i, m in enumerate(entries)]
        self.next_idx = len(self.entries) + 1
        self.hosts = [{"child_node_idx": str(i + 1), "MACAddress": m, "IPAddress": ip, "HostName": n, "Active": "1"}
                      for i, (m, ip, n) in enumerate(hosts)]
        self.logged_in, self.logins, self.logouts, self.calls, self.sid = False, 0, 0, [], ""
        self.reachable = True

    def _enc(self, obj):
        return aes.cbc_encrypt(json.dumps(obj).encode(), self.sid[:16].encode(), self.IV).hex()

    def __call__(self, method, url, body=None, timeout=15):
        parts = urlsplit(url)
        assert parts.netloc == "192.168.254.254"
        if method == "GET":
            q = parse_qs(parts.query)["ajaxmethod"][0]
            if q == "is_encrypt":
                return 200, json.dumps({"enable": 1})
            if q == "get_refresh_sessionid":
                self.sid = secrets.token_hex(16)
                return 200, json.dumps({"sessionid": self.sid})
            return 400, ""
        data = json.loads(aes.cbc_decrypt(bytes.fromhex(body), self.sid[:16].encode(), self.IV))
        assert data["sessionid"] == self.sid
        path, ajax, obj = parts.path, data["ajaxmethod"], data["dataObj"]
        self.calls.append((path, ajax, obj))
        if path == "/api/sign/DO_WEB_LOGIN":
            self.logins += 1
            if obj == {"username": "admin", "password": PASSWORD}:
                self.logged_in = True
                return 200, "0|"
            return 200, "4|"
        if path == "/api/sign/DO_WEB_LOGOUT":
            self.logouts += 1
            self.logged_in = False
            return 200, "0"
        if path == "/api/tmp/FHNCAPIS":
            return 200, self._enc({"ModelName": "HG6143D1"})
        if not self.logged_in:
            return 418, ""
        if ajax == "get_value_by_xmlnode":
            values = {"X_FH_FireWall.MACFMode": self.mode, "X_FH_FireWall.MACFEnable": self.enable}
            return 200, self._enc({k: values[v] for k, v in obj.items()})
        if ajax == "get_xml_childnode_value":
            rows = self.entries if obj["url"] == "X_FH_FireWall.MACFilter." else self.hosts
            return 200, self._enc({"data": rows})
        if ajax == "add_set_xmlnode":
            self.entries.append({"child_node_idx": str(self.next_idx), **obj["setNode"]["value"]})
            self.next_idx += 1
            return 200, self._enc({"result": 0})
        if ajax == "del_xmlnode":
            self.entries = [e for e in self.entries if e["child_node_idx"] != obj["index"]]
            return 200, self._enc({"result": 0})
        return 200, self._enc({"result": 1})

    def macs(self):
        return [normalize_mac(e["MAC"]) for e in self.entries]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def fake():
    return FakeFiberhome(entries=["10:22:33:44:55:66"], hosts=[("aa:bb:cc:00:00:07", "192.168.254.7", "phone")])


@pytest.fixture
def control(tmp_path, fake):
    c = RouterControl(tmp_path / "router_blocks.json", transport=fake, clock=Clock())
    c.set_host("192.168.254.254")
    return c


# ----- AES and helpers -------------------------------------------------------
def test_aes_matches_fips197_and_sp800_38a_vectors():
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    block = aes.encrypt_block(bytes.fromhex("00112233445566778899aabbccddeeff"), aes._expand_key(key))
    assert block.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51")
    cipher = aes.cbc_encrypt(plain, key, bytes(range(16)))
    assert cipher[:32].hex() == "7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2"
    assert aes.cbc_decrypt(cipher, key, bytes(range(16))) == plain


@pytest.mark.parametrize("value,expected", [("aa-bb-cc-dd-ee-0f", "AA:BB:CC:DD:EE:0F"), ("AABBCCDDEE0F", "AA:BB:CC:DD:EE:0F")])
def test_mac_normalised(value, expected):
    assert normalize_mac(value) == expected


@pytest.mark.parametrize("value", ["", "ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00", "01:00:5e:00:00:01",
                                   "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:ff:00", "aa:bb-cc:dd:ee:ff", "gg:bb:cc:dd:ee:ff"])
def test_bad_macs_rejected(value):
    with pytest.raises(ValueError):
        normalize_mac(value)


# ----- detection and unlock --------------------------------------------------
def test_detects_fiberhome_and_model(control):
    control.detect()
    s = control.state()
    assert s["driver"] == "fiberhome" and s["model"] == "HG6143D1" and s["supported"] and not s["unlocked"]


def test_unknown_router_falls_back_to_manual(tmp_path):
    c = RouterControl(tmp_path / "r.json", transport=lambda *a, **k: (404, ""))
    c.set_host("192.168.1.1")
    c.detect()
    assert c.state()["driver"] == "manual" and not c.state()["supported"]
    with pytest.raises(RouterUnsupported):
        c.unlock("admin", PASSWORD)


def test_wrong_password_is_not_retried_or_kept(control, fake):
    with pytest.raises(RouterAuthError, match="rejected"):
        control.unlock("admin", "wrong")
    assert fake.logins == 1 and not control.unlocked()


def test_password_kept_in_memory_only(control, fake, tmp_path):
    control.unlock("admin", PASSWORD)
    control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07", label="phone")
    assert control.unlocked() and not fake.logged_in  # Logged out after every action.
    assert PASSWORD not in json.dumps(control.state())
    assert all(PASSWORD not in p.read_text(encoding="utf-8") for p in tmp_path.iterdir() if p.is_file())


def test_idle_timeout_and_lock_forget_password(control):
    control.unlock("admin", PASSWORD)
    control.clock.now += 601
    assert not control.unlocked()
    with pytest.raises(RouterAuthError, match="locked"):
        control.check()
    control.unlock("admin", PASSWORD)
    control.lock()
    assert not control.unlocked() and control._credentials is None


def test_changing_router_locks_controls(control):
    control.unlock("admin", PASSWORD)
    control.set_host("192.168.1.1")
    assert not control.unlocked() and control.state()["driver"] == ""


# ----- blocking ---------------------------------------------------------------
def test_block_adds_verifies_and_records(control, fake):
    control.unlock("admin", PASSWORD)
    result = control.block(ip="192.168.254.7", mac="aa-bb-cc-00-00-07", label="Phone")
    assert result["mac"] == "AA:BB:CC:00:00:07" and fake.macs() == ["10:22:33:44:55:66", "AA:BB:CC:00:00:07"]
    block = control.state()["blocks"][0]
    assert block["on_router"] is True and block["owned"] and block["label"] == "Phone"
    assert RouterControl(control.path).blocked_macs() == {"AA:BB:CC:00:00:07"}  # Ledger persisted.
    methods = {ajax for _, ajax, _ in fake.calls}
    assert methods <= {"DO_WEB_LOGIN", "DO_WEB_LOGOUT", "get_value_by_xmlnode", "get_xml_childnode_value", "add_set_xmlnode"}
    assert fake.logins == fake.logouts


def test_block_resolves_mac_from_router_when_unknown(control, fake):
    control.unlock("admin", PASSWORD)
    assert control.block(ip="192.168.254.7")["mac"] == "AA:BB:CC:00:00:07"


def test_whitelist_mode_is_refused_and_never_changed(control, fake):
    fake.mode = "white"
    control.unlock("admin", PASSWORD)
    with pytest.raises(RouterSafetyError, match="whitelist mode an entry lets ONLY"):
        control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07")
    assert fake.mode == "white" and fake.macs() == ["10:22:33:44:55:66"] and not control.blocked_macs()
    assert not fake.logged_in


def test_own_and_router_macs_are_protected(control, fake):
    control.unlock("admin", PASSWORD)
    with pytest.raises(RouterSafetyError):
        control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07", protected_macs={"AA-BB-CC-00-00-07"})
    assert fake.macs() == ["10:22:33:44:55:66"]


def test_full_filter_is_refused(control, fake):
    fake.entries = [{"child_node_idx": str(i), "MAC": f"02:00:00:00:00:{i:02X}", "Enable": "1"} for i in range(1, 33)]
    control.unlock("admin", PASSWORD)
    with pytest.raises(Exception, match="full"):
        control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07")


def test_unblock_removes_only_entries_the_app_added(control, fake):
    control.unlock("admin", PASSWORD)
    control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07")
    control.block(ip="192.168.254.9", mac="10:22:33:44:55:66")  # Already on the router.
    with pytest.raises(RouterSafetyError, match="already on the router"):
        control.unblock("10:22:33:44:55:66")
    control.unblock("aa:bb:cc:00:00:07")
    assert fake.macs() == ["10:22:33:44:55:66"]
    assert control.blocked_macs() == {"10:22:33:44:55:66"}
    control.forget("10:22:33:44:55:66")
    assert fake.macs() == ["10:22:33:44:55:66"] and not control.blocked_macs()


def test_reapply_to_a_replacement_router(tmp_path, control):
    control.unlock("admin", PASSWORD)
    control.block(ip="192.168.254.7", mac="aa:bb:cc:00:00:07")
    new_router = FakeFiberhome()
    moved = RouterControl(control.path, transport=new_router, clock=Clock())
    moved.set_host("192.168.254.254")
    moved.unlock("admin", PASSWORD)
    assert moved.reapply()["added"] == 1 and new_router.macs() == ["AA:BB:CC:00:00:07"]
    assert moved.reapply()["added"] == 0


def test_driver_allowlist_blocks_other_router_settings(fake):
    driver = FiberhomeDriver("192.168.254.254", fake)
    for method, obj in [("set_value_by_xmlnode", {"url": {"MACFMode": "X_FH_FireWall.MACFMode"}, "value": {"MACFMode": "white"}}),
                        ("del_xmlnode", {"url": "InternetGatewayDevice.WANDevice.1.", "index": "1"}),
                        ("add_set_xmlnode", {"url": "X_FH_FireWall.URLFilter.", "setNode": {}}),
                        ("get_value_by_xmlnode", {"x": "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.PreSharedKey"})]:
        with pytest.raises(RouterSafetyError):
            driver._call(method, obj)
    assert fake.calls == []


def test_session_taken_over_is_reported(control, fake):
    control.unlock("admin", PASSWORD)
    real_login = fake.__call__

    def kicked(method, url, body=None, timeout=15):
        status, text = real_login(method, url, body, timeout)
        if url.endswith("DO_WEB_LOGIN"):
            fake.logged_in = False  # Someone else took the session.
        return status, text
    control.driver.transport = kicked
    with pytest.raises(RouterAuthError, match="ended the admin session"):
        control.check()


# ----- HTTP integration ------------------------------------------------------------
@pytest.fixture
def server(tmp_path, monkeypatch, fake):
    import threading
    router = RouterControl(tmp_path / "router_blocks.json", transport=fake)
    service = gui.MonitorService(access=AccessList(tmp_path / "access.json"), auth=AdminAuth(tmp_path / "admin.json"),
                                 firewall=Firewall(lambda s: (0, "", ""), admin_check=lambda: False),
                                 transport=lambda ip, t, s: Probe(s, "reply", 1), router=router,
                                 own_macs=lambda: {"DE:AD:BE:EF:00:01"})
    service.interfaces = [{"adapter": "Wi-Fi", "ip": "192.168.254.10", "netmask": "255.255.255.0",
                           "network": "192.168.254.0/24", "hostname": "pc", "gateway": "192.168.254.254"}]
    service.selected = 0
    service.macs = {"192.168.254.7": "AA-BB-CC-00-00-07", "192.168.254.254": "EC-E6-A2-D7-12-D0"}
    service.read_arp = lambda: None
    monkeypatch.setattr(gui, "SERVICE", service)
    httpd = gui.LocalServer(("127.0.0.1", 0), gui.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def test_router_endpoints_need_admin_and_signout_locks(server, fake):
    from tests.test_features import call
    assert call(server, "/api/router/unlock", {"username": "admin", "password": PASSWORD})[0] == 401
    _, _, cookie = call(server, "/api/auth/setup", {"username": "ralph", "password": "correct horse"})
    session = cookie.split(";")[0]
    status, data, _ = call(server, "/api/router/unlock", {"username": "admin", "password": PASSWORD}, cookie=session)
    assert status == 202 and data["router"]["unlocked"] and data["router"]["model"] == "HG6143D1"
    assert PASSWORD not in json.dumps(data)
    status, data, _ = call(server, "/api/router/block", {"ip": "192.168.254.7"}, cookie=session)
    assert status == 202 and data["router_result"]["mac"] == "AA:BB:CC:00:00:07"
    assert gui.SERVICE.router_blocked("192.168.254.7") and data["router"]["blocks"][0]["on_router"] is True
    status, data, _ = call(server, "/api/router/block", {"ip": "192.168.254.254"}, cookie=session)
    assert status == 400 and "router or this computer" in data["error"]
    call(server, "/api/auth/logout", {}, cookie=session)
    assert not gui.SERVICE.router.unlocked()
