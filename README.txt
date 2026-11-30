NIGHTWAVE - CCS 234 Network Monitoring and Performance Analysis System

Authors: Ralph Martin Chua; Herald Kent Amolong; Ivan Clyde Sagala.
Course instructions describe an individual project. Confirm the group arrangement
and final filename with the instructor before submission.

A local web application for Windows (Python 3.10+). It discovers devices on a
network you are authorized to test, measures connection health, and lets an
administrator act on what it finds. The server binds only to 127.0.0.1 and all
interface files are bundled locally.


QUICK START
-----------
From the SourceCode folder:

    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe main.py

Or double-click one of the launchers in SourceCode/:
  - Start Network Monitor.bat          normal use (monitoring, reports, access lists)
  - Start Network Monitor (Admin).bat  also allows Windows Firewall block rules

The app prints a local URL and opens it in your browser. Press Ctrl+C in the
terminal to stop it. Full instructions: SourceCode/README.md and
SourceCode/INSTALLATION.md.


FEATURES
--------
- Discovery: bounded ICMP sweep of the selected adapter's real subnet
  (at most 256 addresses, 4 packets each), using the Windows ICMP API.
- Connectivity tests: 4/10/20/50 probes with loss, average and maximum latency.
- Live monitor: continuous ping every 1, 2 or 5 s with linked ping, jitter
  (RFC 3550) and packet-loss graphs; up to 8 at once.
- Network map: router, this computer and every discovered or monitored device,
  coloured by access status and live health.
- Device identification: names via mDNS, NetBIOS and UPnP/SSDP; brand from the
  bundled IEEE MAC registry; private (randomized) MACs are flagged. Devices can
  be renamed by MAC.
- Access control: allowlist/blocklist, with optional Windows Firewall rules in
  a dedicated "CCS234 Network Monitor" group. Blocked addresses are never probed.
- Router control: block a device from the WHOLE network (not just this PC) by
  adding its MAC address to the router's blacklist. Supported: Fiberhome ONTs
  such as the Globe HG6145D2; other routers get step-by-step manual instructions.
  The router password is typed in when needed, kept in memory only, and never
  saved. The app can only add/remove blacklist entries; it cannot change any
  other router setting.
- Administrator account: salted PBKDF2-SHA256 password, 30-minute sessions;
  only the administrator can trust, block or change firewall rules.
- Things to fix: the Overview page lists current problems in plain words
  (for example "Unknown device on your network"), each with a "What to do" line
  and a highlighted fix button ("It's mine: trust it", "Block them again on the
  router", "Test again"). The Fix issues page (sidebar) shows the full list,
  grouped into "Needs attention now", "Should check" and "Tips".
- Reports: TXT, JSON and PDF, generated locally.

Use it only on networks and devices you own or have permission to test.


REPOSITORY CONTENTS
-------------------
SourceCode/      application, tests, launchers and verification output
Documentation/   proposal, progress report, final technical report
Presentation/    slide deck
Evidence/        recorded test runs, live validation and screenshots
VideoDemo/       demonstration script and checklist
tools/           helper scripts (OUI registry builder, repository sync)


TESTING
-------
    cd SourceCode
    .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    .\.venv\Scripts\python.exe -m pytest -q

Unit tests use mocked inputs and never scan the network.
Current result: 155 passed, Windows/Python 3.10.10, 2026-11-30.

Earlier real validation (2026-10-27): 254 local addresses tested, 14 responding;
router 4/4 replies, average 13.75 ms, maximum 23 ms, 0% loss. These are
short-sample observations, not a complete inventory or security audit. Raw
private network evidence stays outside the archive.


LIMITATIONS
-----------
IPv4 and Windows only. No throughput testing, port scanning, packet capture or
password audit. Network-wide blocking needs a supported router; on other routers
the Disconnect option blocks the device from this PC and shows the router steps.
A router blacklist entry stops the device's traffic, but depending on firmware it
may still appear connected to Wi-Fi. Phones with a private (randomised) MAC can
rejoin with a new address. Live-monitor history is kept in memory only.


SUBMISSION CHECKLIST
--------------------
Archive name (provisional): CHUA_RALPH_MARTIN_FINALPROJECT.zip
- Update the presentation and documentation for the new features (pending;
  see PROJECT_STATUS.md).
- Record the 5-10 minute formal-attire demonstration video (not done yet).
- Obtain the referenced page template.
- Resolve individual/group naming with the instructor.
- Review private information in the documentation.
- Obtain final personal approval. No Teams upload has been performed.
