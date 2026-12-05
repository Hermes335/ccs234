# Nightwave video demo: script and edit sequence

**Status: An editable Clueso app walkthrough is available; see [CLUESO_HANDOFF.md](CLUESO_HANDOFF.md). Campus footage, presenter voiceovers, and a fresh test-run recording are still needed for the final course video. The older RoughCut/ video is superseded.**

Target length: **7:45**. The course requires a 5-10 minute video, formal attire, application startup, program features, testing results, and final output. Campus footage frames the story; the actual app demonstration is the main body. Use a network the presenters are authorized to test. A campus location does not imply permission to scan the campus network.

## Voice and footage plan

- **Human on camera:** Sagala, Chua, and Amolong each speak in the campus opening and conclusion, filmed in formal attire.
- **Human voiceover:** Sagala explains startup and discovery; Chua explains connectivity, live monitoring, and insights; Amolong explains testing and the final report. This gives each presenter a substantial part of the actual demonstration.
- **AI voice:** three short transitions at 0:00, 3:30, and 6:25. Use one neutral voice, not a clone or imitation of a person.
- **Screen footage:** the real Nightwave browser app and terminal. Keep the cursor visible and browser text readable. Do not simulate successful results.

**Video frame and app size:** Build the final video in landscape 16:9 at 1920 x 1080, 30 fps. Record Nightwave in a full-size Chrome or Edge window, preferably full-screen with F11, **not** inside the VS Code web opener or a mobile/narrow viewport. Start at 125% browser zoom and check that the sidebar, controls, tables, and headings remain visible; adjust zoom only if a test capture shows clipping or unreadable text. Fill the video frame with the app during the demo. Use brief editorial close-ups for small results, but do not shrink the whole app into a small decorative panel, stretch it, or crop away essential controls. Film campus clips in the same 16:9 orientation so they drop into the reserved slots cleanly.

**AI voice in the Clueso draft:** Juniper (English, ElevenLabs) reads short sections of the current draft. The timed script below is the plan for the full course video; its longer AI lines have not all been recorded. Review pronunciation and regenerate only the final AI lines after the complete sequence is assembled. Keep the presenters' lines in their own voices. A generative video model is unnecessary for the app footage; use actual screen capture.

Every bracketed item below is a placeholder for the **actual recorded result**. Replace it before recording the voiceover. Do not read a placeholder aloud.

| Presenter | Campus lines | Demo voiceover |
| --- | --- | --- |
| Ivan Clyde Sagala | Opening question; first conclusion line | Startup, scope, discovery |
| Ralph Martin Chua | Network questions; second conclusion line | Connectivity, live monitor, insights |
| Herald Kent Amolong | Nightwave introduction; final conclusion line | Testing results, report and final output |

These are proposed speaking roles for the three named collaborators. The course brief describes an individual project, so confirm that the instructor accepts a three-presenter submission before filming the group version.

## Timed sequence and exact lines

### 0:00-0:14 | Campus opening | AI voice

**Picture:** Wide campus shot, then presenters walking toward a laptop. Title: `NIGHTWAVE | Network Monitoring and Performance Analysis System`.

**AI VO:** "A network can feel slow or unreliable, but one symptom rarely tells the whole story. Nightwave helps turn local network signals into measurements we can explain."

**Edit:** Cut on *Nightwave* to a clear view of the laptop. Keep natural campus sound low under the narration.

### 0:14-0:45 | The pitch | All three on camera

**Picture:** All three in formal attire on campus. Use one group shot and a close shot for each line. Show each speaker's name in a lower third.

**Sagala:** "When a connection slows, what can we actually measure?"

**Chua:** "Which devices respond, how long do replies take, and are packets being lost?"

**Amolong:** "Nightwave brings discovery, connectivity tests, statistics, and reports into one local workspace. We'll demonstrate it and explain what its results can, and cannot, tell us."

**Edit:** The final sentence leads into the real screen recording.

### 0:45-1:20 | Startup and scope | Sagala VO

**Picture:** Start in PowerShell inside `SourceCode`. Run `python main.py` with the installed environment, show the local URL, then the unmeasured browser Overview. Refresh adapters and select the authorized adapter. Hide credentials.

**Sagala VO:** "We start the Python application, which opens Nightwave in a browser on this computer. The Overview has no measured results yet. We select the active adapter, and the app reads its IPv4 address and mask to define the local scope. We'll test only a network and target we have permission to use. The browser is the interface; network checks run through the local Python service."

**Label:** `CURRENT APP | Authorized test network | Unmeasured at startup`.

### 1:20-2:30 | Discovery | Sagala VO

**Picture:** Show Discovery, selected adapter/subnet, and authorization control. Start the bounded scan. Let real progress appear. If it runs long, use a jump cut labeled `Scan elapsed time`; keep the start and final result. Crop or blur identifiers that should not be shared.

**Sagala VO:** "Here we confirm the scope and start discovery. Nightwave probes candidate IPv4 addresses within the selected subnet, with a cap of 256 addresses and up to four ICMP packets per candidate. The result lists addresses that responded; it is not a complete inventory of every device on the router. Some devices ignore ping or are isolated from other clients. In this recording, [ACTUAL RESPONDER COUNT] addresses responded out of [ACTUAL CANDIDATE COUNT] candidates. We'll choose one authorized target for a closer connectivity test."

**If no live scan is available:** Replace the last two sentences. Label saved October 2026 evidence `HISTORICAL | Earlier app version`, and do not call it a current-browser scan.

### 2:30-3:30 | Connectivity | Chua VO

**Picture:** Open Connectivity, choose an authorized responding device or router, select four probes, and show the actual replies and summary. Do not read private IP addresses aloud.

**Chua VO:** "A discovery reply tells us a target answered at least once. A connectivity test gives a more useful sample. We select this authorized target and send four bounded ICMP probes. The individual results are [READ ACTUAL VALUES OR STATUS]. Nightwave calculates the mean and maximum from replies, and packet loss from confirmed attempts. This sample reports [ACTUAL MEAN] milliseconds mean latency and [ACTUAL LOSS] percent packet loss. A short test describes this moment; it does not establish long-term reliability."

**If no replies:** "This target did not answer this sample. That alone cannot tell us whether it is offline, filtered, or isolated."

### 3:30-4:05 | Statistics | AI voice

**Picture:** Open Statistics. Hold the cards and per-probe graph long enough to read. Highlight fields subtly without changing any displayed number.

**AI VO:** "The Statistics view turns those replies into a compact picture. Average and maximum latency use successful replies. Packet loss describes confirmed attempts without a reply. Jitter shows how reply time changes between samples. If no measurement exists, Nightwave shows N/A instead of inventing a value. These figures help troubleshooting, but ICMP does not test whether every application or service is available."

### 4:05-4:45 | Live trend and insights | Chua VO

**Picture:** Briefly show Live monitor on a permitted target and stop it after visible samples. Then open Insights and show real action items. If monitoring is unavailable, spend the time on two genuine Insights items.

**Chua VO:** "For change over time, the Live monitor keeps sampling until we stop it. Its ping, jitter, and loss graphs help us spot unstable periods. Insights turns measured evidence into suggested actions. These are project rules and general advice, not a security audit. A device marked blocked in Nightwave is suppressed from this app's probes; it is not automatically banned from the router."

**Edit:** Never show an empty monitor while claiming a trend was measured.

### 4:45-5:30 | Testing results | Amolong VO

**Picture:** Show a fresh `pytest -q` run from `SourceCode` through the final summary. Record a continuous terminal capture if needed. Do not announce a count before the run finishes.

**Amolong VO:** "The live demo is one kind of evidence. We also test the code with repeatable, mocked network inputs. These tests cover validation, scope limits, timeout handling, calculations, reports, and other behavior without scanning a real network. This run finished with [ACTUAL PASS COUNT] passing tests and [ACTUAL FAILURE COUNT] failures. Tests support the implementation; the screen recording shows the measurements taken on our authorized network."

**If the run fails:** Show the failure honestly, resolve it, and rerun before the final take if possible. Do not splice an old success over a new failure.

### 5:30-6:25 | Report and final output | Amolong VO

**Picture:** Open Reports after the live test. Export a PDF and open the saved file. Show its timestamp, measurements, statistics, and action items. Briefly show JSON/TXT options if time allows. Review addresses and hostnames before sharing.

**Amolong VO:** "Finally, we turn this session into a local report. Nightwave offers PDF, JSON, and TXT. We export a PDF and open the saved file, rather than only showing the download button. It records when the snapshot was created and includes measured results, computed statistics, and suggested next steps. This makes the output useful for later comparison and for explaining our conclusion. Reports can contain local network identifiers, so we review them before sharing."

**Edit:** Hold the report's first page and one results page long enough to read.

### 6:25-6:50 | Evidence bridge | AI voice

**Picture:** Real Statistics screen next to the exported report, or a slow report scroll. Label current footage `CURRENT DEMO`. If October 2026 values appear, label them `HISTORICAL | Earlier app version | 27 Oct 2026`.

**AI VO:** "The useful result is more than a list of addresses. It is a trace from an authorized test, through individual replies and calculated statistics, to a report that preserves both findings and limits. Older saved measurements remain clearly dated and separate from this demonstration."

### 6:50-7:30 | Campus conclusion | All three on camera

**Picture:** All three on campus in formal attire. Give each a close shot for their line, then return to the group shot. Optionally cut once to the laptop with the report open.

**Sagala:** "Nightwave brings the course's core capabilities together: discovery, connectivity testing, statistics, reports, and recommendations."

**Chua:** "What you just saw is a real app demonstration supported by automated tests. Ping may miss devices, and a short sample cannot establish long-term performance."

**Amolong:** "Our next step is to repeat authorized measurements and improve what the app can explain. Thank you for watching."

### 7:30-7:45 | End card

**Picture:** Nightwave logo, project title, `Ivan Clyde Sagala | Ralph Martin Chua | Herald Kent Amolong`, `CCS 234`, and `AI narration used in selected sections`. Fade out by 7:45. No new feature claims.

## Edit handoff: replaceable slots

| Slot | Media to supply later | Position |
| --- | --- | --- |
| `CAMPUS_OPEN` | Landscape B-roll and presenter introduction, formal attire | 0:00-0:45 |
| `APP_START` | Current browser app startup and adapter selection | 0:45-1:20 |
| `APP_DISCOVERY` | Authorized scan and its actual result | 1:20-2:30 |
| `APP_CONNECTIVITY` | Four actual probes and summary | 2:30-3:30 |
| `APP_STATS_INSIGHTS` | Statistics, optional live monitor, Insights | 3:30-4:45 |
| `TEST_RUN` | Fresh test run through final summary | 4:45-5:30 |
| `APP_REPORT` | Actual export and opened final report | 5:30-6:50 |
| `CAMPUS_CLOSE` | Presenter conclusion, formal attire | 6:50-7:30 |
| `AI_VO_01/02/03` | One neutral synthetic voice reading only marked lines | 0:00, 3:30, 6:25 |
| `SAGALA_VO` | Sagala's startup and discovery narration | 0:45-2:30 |
| `CHUA_VO` | Chua's connectivity, live monitor, and Insights narration | 2:30-3:30; 4:05-4:45 |
| `AMOLONG_VO` | Amolong's testing and report narration | 4:45-6:25 |

Record campus clips in 16:9 landscape with 2-3 seconds of silence before and after each line. Capture the full-size browser at 1920 x 1080 and 30 fps where the display supports it; otherwise use the highest available 16:9 desktop capture, aiming for at least 1600 x 900. Turn off notifications, preview the footage at normal playback size, and confirm text is readable. Match voice levels during editing. Retake words that explain a result if the actual value changes. The final recording must remain within 5-10 minutes.
