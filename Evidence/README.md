# Evidence provenance and privacy

- `mocked/`: pytest results from the original baseline (64 tests). Synthetic fixtures, no network calls. The current suite has 155 tests (2026-11-30); rerun pytest to refresh this folder.
- `offline/`: actual GUI integration checks using explicitly mocked data.
- `live/`: genuine authorized home-network ICMP results and consent record. Four packets per candidate address. Router results reuse the discovery probes.
- `screenshots/`: actual application windows from the original 2026-10-27 Tkinter version. Startup is unmeasured; subsequent screens display recorded live results. See PROVENANCE.txt. **These predate the current web interface** (network map, live monitor, access control, router control, Things to fix) and should be replaced with new screenshots for the presentation and documentation.
- No simulated Packet Tracer measurements were used.
- Router control: detection was verified read-only against the real router (no login). Blocking and unblocking were tested by the user on their own home network; no router password or router evidence is stored here.

Private local addresses and hostnames remain in this local Evidence folder. The submission ZIP excludes raw live evidence. The technical report intentionally includes limited screenshots and the router sample to meet the evidence requirement; review these before sharing.
