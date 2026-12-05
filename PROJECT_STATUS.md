# Project status

Updated 2026-11-30 (Asia/Manila).

| Phase | Status | Evidence / remaining work |
|---|---|---|
| 1 Requirements | Complete with documented external unknowns | Both PDFs read in full; REQUIREMENTS.md |
| 2 Application | **Complete; user confirmed working** | Original five features plus NIGHTWAVE web interface, admin account, access control (allowlist/blocklist, Windows Firewall rules), live monitoring, network map, device identification, router control (network-wide MAC blocking on the Fiberhome HG6145D2) and a plain-language Fix issues page (plus Overview summary) with one-click fix buttons |
| 3 GUI | Complete | Local browser interface (`netmonitor/web/`) replaced the original six-tab Tkinter window; `tools/gui_smoke.py` still targets the old Tkinter GUI and is outdated |
| 4 Tests | Passed | 155 passed on 2026-11-30 (126 earlier + 27 router control + 2 Things to fix) |
| 5 Real validation | Complete for authorized sample; router control tested by user | Original 2026-10-27 live capture retained. Router detection verified read-only against the real router; blocking/unblocking tested by the user on the home network |
| 6 Documentation | **Outdated: must be updated** | Final_Technical_Report.pdf, Progress_Report.pdf and Project_Proposal.pdf (2026-11-22) predate access control, live monitoring, network map, device identification and router control. VERIFICATION_SUMMARY.md still cites 64 tests. Template compliance still pending |
| 7 Presentation | **Outdated: must be updated** | CCS234_Presentation.pptx (2026-10-27) shows the original Tkinter app and 64 tests; needs the new features, screenshots and current test results |
| 8 Video demo | **Not done** | 5-10 minute demonstration not recorded yet; VideoDemo/DEMO_SCRIPT.md and RECORDING_CHECKLIST.md must first be updated for the new features |
| 9 Packaging | Rebuild after docs, deck and video | CHUA_RALPH_MARTIN_FINALPROJECT.zip predates the current application and has no video |

## Remaining work

### Presentation (Presentation/CCS234_Presentation.pptx)
1. Replace Tkinter screenshots with the web interface (dashboard/network map, discovery, live monitor, access control, router control).
2. Add slides for: admin account and access control; live monitoring and network map; device identification; router control (how a device is blocked network-wide, the safety design, and the driver approach for other routers).
3. Update the test count to 155 and the architecture/module list (`router.py`, `aes.py`, `monitor.py`, `insights.py`, `identify.py`, `auth.py`, `access.py`, `firewall.py`, `web/`).

### Documentation (Documentation/)
1. Final Technical Report: add design, implementation and testing sections for the new features, including router control's safety rules (blacklist-only, call allowlist, no stored router password, verify-after-change, protected own/router MACs) and its limits (private MACs; device may stay associated to Wi-Fi).
2. Progress Report and Proposal: update only if the instructor expects them to reflect the final scope.
3. VERIFICATION_SUMMARY.md: update to 155 tests and add the router-control checks.
4. Regenerate the PDFs and check page length, fonts and layout as before.

### Video demo (VideoDemo/)
1. Update DEMO_SCRIPT.md and RECORDING_CHECKLIST.md for the web interface and new features: discovery and network map, live monitor, access control, and router control (block a spare device, show it lose internet, then unblock).
2. Record the 5-10 minute demonstration in formal attire. Do not show the router password or other private identifiers on screen.
3. Review the recording and add it to the archive.

### Unchanged personal actions
1. Obtain instructor approval of the three-author arrangement and final archive filename, since both PDFs specify an individual project.
2. Provide the institutional page template or confirm the current formatting is acceptable.
3. Confirm the December 4 versus December 5 deadline; plan for December 4.
4. Review private identifiers (router model, MAC addresses, SSID) in new screenshots and reports, then rebuild the archive and submit.

## Audit trail

- 2026-10-27: requirements, base application, live validation, documents, deck and archive produced (details in git history and Evidence/).
- 2026-11-20 to 11-29: progress-report changes; access control, live monitoring, network map and device identification added; NIGHTWAVE interface and logo.
- 2026-11-30: router control added (Fiberhome driver, manual fallback, in-memory router password, re-apply after router change). 153 tests passed. User reported the application works.

Overall: the application is finished. The presentation, documentation and video demo remain, followed by rebuilding the archive.
