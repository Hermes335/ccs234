# CCS 234 Network Monitoring and Performance Analysis System

Local web application using Python 3.10 or newer. The interface is served from loopback and opens in your browser; all HTML, CSS and JavaScript are included locally. Authors supplied: Ralph Martin Chua, Herald Kent Amolong, Ivan Clyde Sagala. The course PDFs describe an individual project; confirm group submission with the instructor.

## Install and run

Open a PowerShell terminal in this SourceCode folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

If `py` is unavailable, substitute `python` on the first line. The app prints a local URL and opens it in your browser. Leave the terminal running while using the app; press Ctrl+C there to stop the server. No administrator shell is needed for monitoring. The application uses the Windows IPv4 ICMP API, not raw sockets or localized ping text. It changes Windows Firewall only when you explicitly ask it to block an address from Access control while running as administrator (see below). The server binds only to 127.0.0.1 and serves its interface assets locally.

## Use

1. Overview: refresh local adapters and select the authorized Wi-Fi/LAN adapter. The actual IPv4 mask determines the network range. No /24 is assumed.
2. Confirm authorization only for a network and devices you own or may test. Do not authorize public, school, workplace or guest networks without permission.
3. Discovery: keep the detected subnet, or enter a smaller subnet within it. Discovery allows at most 256 addresses and sends at most four ICMP packets to each candidate. Eight workers keep it bounded. An 800 ms timeout applies per packet.
4. Select a responding device, or enter an authorized IP/hostname in Connectivity. Choose 4, 10, 20 or 50 probes (tests over 4 packets are paced 200 ms apart), or start a live monitor. Name resolution is bounded; the resolved IP must remain within the selected adapter subnet.
5. Review individual responses, statistics and rule-based advice. Download reports as TXT, JSON or PDF. Reports are generated locally. Review addresses/hostnames before sharing.
6. Access control: keep an allowlist of trusted devices and a blocklist (see below).
7. Cancel stops new probes; in-flight probes finish within their timeout. Stop the server with Ctrl+C in its terminal; that also stops every live monitor. Live monitors run only when you start them.

For networks larger than /24, select a /24 or smaller portion of the real detected network. IPv6 discovery is outside this version's scope. For multi-adapter hosts, Windows chooses the route to a destination; adapter selection constrains destination scope but does not bind the outgoing interface.

## Overview map, live monitor and action items

- **Network map** (Overview): the router at the centre, this computer and every device that answered discovery or is being monitored. Ring colour shows access status (trusted / unknown / blocked); a link turns green/amber/orange/red with the live health of a monitored device and shows its current ping. Click a device for its IP, MAC, name and live figures, plus Monitor, Test, Trust, Block and Disconnect buttons. The same buttons appear in the Connected devices table.
- **Live monitor**: continuous ping (every 1, 2 or 5 s) until you stop it, with three linked graphs: ping, jitter (RFC 3550 smoothed) and packet loss over the last 10 probes. Hover a graph to read all three values at that moment. Up to 8 monitors at once; each stops itself after 2 hours, or if its address is blocklisted. Health labels (good / fair / poor / down) use project heuristics: poor means loss ≥5%, average ≥100 ms or jitter ≥30 ms.
- **Action items** (Insights and Reports pages): each finding (unknown device, no reply, high loss or latency, unstable live connection, missing firewall rule) carries buttons that act on it. Downloaded TXT/PDF/JSON reports list the same items as suggested steps, because a file cannot run actions.
- **Disconnect**: a computer cannot remove another device from Wi-Fi; only the router can. The Disconnect dialog offers (1) cutting the device off from this PC (blocklist plus, when elevated, Windows Firewall rules) and (2) opening the router's admin page with the device's MAC address ready to copy so you can block it there.
- The router and this computer can never be blocked; doing so would cut this computer off.
- **Device names and brands**: after discovery (or *Identify devices*), each responding device gets one mDNS query (UDP 5353; Apple and Android devices often answer with their name), one NetBIOS query (UDP 137; Windows PCs answer with their computer name) and one UPnP/SSDP search on the LAN (TVs, media players and printers report name and model). The brand comes from the MAC address via the bundled IEEE registry (`netmonitor/data/oui.tsv.gz`, rebuilt with `tools/build_oui.py`). The device type (phone, computer, TV…) is inferred and marked "(likely)" when it rests on the brand alone. Many phones use a **private (randomized) MAC address**; those show as "Private-MAC device" because their brand cannot be read. The administrator can **Rename** any device; the name is stored against its MAC so it survives IP changes.
- **Selecting devices**: tick devices in *Connected devices* and use *Trust selected*, *Block selected…* (optionally with Windows Firewall rules, created in one batch) or *Unblock selected* (administrator only). Blocked devices stay listed and on the map, marked "not probed", so they can be unblocked; the router and this computer are skipped automatically.

## Administrator account

The first person to open Access control (or press *Set up admin*) creates the administrator username and password. Only a signed-in administrator can trust, block, disconnect, remove list entries or change firewall rules; everyone else can view and monitor. The password is stored only as a salted PBKDF2-SHA256 hash in `%LOCALAPPDATA%\CCS234NetworkMonitor\admin.json`; sessions are HttpOnly, SameSite=Strict cookies that end after 30 minutes of inactivity; five wrong passwords lock sign-in for 30 seconds. Change the password from Access control. To reset a forgotten password, close the app and delete `admin.json`. Anyone with access to this Windows account can do the same, so the login protects the app's controls, not the computer.

The app administrator and Windows administrator are separate: the app login decides *who* may block; running `Start Network Monitor (Admin).bat` decides whether a block can also create Windows Firewall rules.

## Access control (allowlist / blocklist)

- **Allowlist**: devices you trust. Discovery labels each responding device Trusted, Blocked or Unknown, and Insights lists unknown responders. Use Trust in the Discovery table or add an IPv4 address on the Access control page.
- **Blocklist**: this app never sends probes to a blocklisted address; discovery skips it and connectivity tests refuse it.
- **Windows Firewall (optional)**: start `Start Network Monitor (Admin).bat` and tick *Also block this address in Windows Firewall*. The app adds one inbound and one outbound block rule for that address, in the rule group `CCS234 Network Monitor`. Removing the entry, moving it to the allowlist or *Remove all rules made by this app* deletes those rules. Other firewall rules are never touched. No allow rules are created: outbound traffic is already allowed, and an inbound allow rule would only widen this computer's exposure.
- Rules affect **this computer only**. To stop a device from using the whole network, block it in your router's admin page (for example by MAC address).
- Lists are saved to `%LOCALAPPDATA%\CCS234NetworkMonitorccess_list.json` and are included in reports. Single IPv4 addresses only; a device whose DHCP address changes needs a router reservation for the entry to stay meaningful.
- While the app runs as administrator, any local program running as the same user can call its loopback API to add block rules for validated IPv4 addresses. Close the elevated app when you are done.

## Interpretation

Average and maximum latency use replies only. Packet loss is `(attempted - replies) / attempted * 100`. Local API errors may not have sent packets and are excluded from the denominator. Empty/unmeasured data is N/A. Windows returns integer milliseconds: 0 means below timer resolution, not physically zero latency. No echo reply can mean filtering, isolation, loss or an unavailable host. Discovery is not guaranteed to find every active device.

Connectivity rules flag loss >=20% or mean RTT >=100 ms. These are project heuristics, not universal standards. Advice never claims that a password is weak or a firewall is disabled; no such settings are inspected.

## Test

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q --junitxml=test-results.xml
```

Unit tests use mocked inputs and never scan your network. Verified baseline: 64 passed on Windows/Python 3.10 on 2026-10-27. Evidence is under `verification/` in the packaged copy. Real validation is documented separately; it is not part of pytest.

## Structure

- `netmonitor/core.py`: data validation, statistics and recommendation rules.
- `netmonitor/network.py`: local metadata, DNS, Windows ICMP and bounded discovery.
- `netmonitor/reports.py`: report snapshots and atomic TXT/JSON/PDF saves.
- `netmonitor/access.py`: persistent allowlist/blocklist and unknown-device advice.
- `netmonitor/firewall.py`: optional Windows Firewall block rules in a dedicated rule group.
- `netmonitor/auth.py`: administrator account, password hashing and sessions.
- `netmonitor/monitor.py`: continuous ping monitors with jitter and loss series.
- `netmonitor/insights.py`: action items and the actions attached to each.
- `netmonitor/gui.py`: loopback HTTP server, JSON API and background workers.
- `netmonitor/web/`: browser interface built with HTML, CSS and JavaScript.
- `tests/`: deterministic unit tests.

Known limitations: IPv4/Windows only; no throughput, port scan, Wireshark or password audit; live-monitor history is kept in memory only (exports keep a summary); no persistence across application sessions other than exports, the access lists and the admin account; report filenames are chosen by the user and reports include timestamps. DNS replies can expose hostnames and may be unavailable. A short sample is too small for long-term reliability conclusions; use a live monitor for that. Gateway and MAC addresses come from Windows' routing table and ARP cache, which can be incomplete.

## Troubleshooting

- Browser did not open: copy the `http://127.0.0.1:...` address from the terminal into a browser while the process is running.
- Missing psutil/reportlab: install requirements using the same Python that launches the app.
- No adapters: confirm Wi-Fi/LAN is connected, then refresh.
- No responses: inspect connectivity and ICMP policy without disabling the firewall indiscriminately.
- PDF save error: check dependencies, folder permissions and whether the file is open elsewhere.
- Firewall option greyed out: the app is not elevated; use `Start Network Monitor (Admin).bat`.
- Out-of-scope error: select the correct authorized adapter and ensure the target resolves inside it.
