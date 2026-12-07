"""Audit report for AnyCam 4.4.0 — D10, D11, F12, B59.

    python docs/audits/tools/mk-audit-4-4-0.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.0 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - D10, D11, F12, B59 - tag 4.4.0" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-06 (4.3.2 first, then 4.4.0). CrystalHeeler's rules for "
           "D10: no setup and no second login; the entities match AnyCam's cards as they are; a camera with no "
           "login shows AnyCam's login prompt on the dashboard; a rename in either place renames both; Home "
           "Assistant restarts only on the user's press (a notice and a Restart button).")]
    s += [h1("Design"),
          table([["Part", "How"],
                 ["Install", "AnyCam copies ha_integration/anycam into Home Assistant's custom_components "
                  "(config.yaml map homeassistant_config, mounted at /homeassistant; Supervisor docker/const.py). "
                  "It copies only when the manifest version differs, and touches no other folder."],
                 ["Entry with no form", "AnyCam posts a Supervisor discovery message (service anycam). Every add-on "
                  "may post one (Supervisor api/middleware/security.py, /discovery on the bypass list); Home "
                  "Assistant starts the flow of the integration with that name (hassio/discovery.py). The flow's "
                  "hassio step makes the entry at once."],
                 ["Restart", "Home Assistant loads a new integration only at a restart. AnyCam's page shows "
                  "a bar with Restart Home Assistant, and a persistent notification after 2 minutes. The button "
                  "asks for confirmation, then calls homeassistant.restart. The integration reports its version "
                  "in a header; a match ends the notice."],
                 ["Link", "The integration calls AnyCam on 127.0.0.1 (both run on the host network), with a token "
                  "kept in /data/ha-token. B101 admits loopback; every /api/ha route also needs the token."],
                 ["Video", "stream_source is AnyCam's go2rtc RTSP relay on 127.0.0.1, never the camera's own "
                  "address, so the camera keeps one connection. Pictures: the card's last picture if under 10 s "
                  "old, else go2rtc's frame.jpeg; a camera with no login gives a picture that says so."],
                 ["State and events", "One WebSocket: the state when it changes (checked each second), and "
                  "motion_started, recording_saved (with the media-source address of a file under /media) and "
                  "camera_offline."],
                 ["Entities", "One device per card, keyed by MAC and channel (else AnyCam's id): camera; motion, "
                  "zone motion, recording, online, logged-in sensors; Record on motion switch; event entity. "
                  "A card or zone that goes takes its entities; a new one adds them."],
                 ["Names", "AnyCam's name onto the device; a device or camera rename in Home Assistant posts the "
                  "name to AnyCam and clears Home Assistant's own override, so later AnyCam renames still show."],
                 ["Login card", "anycam-card.js, loaded by the integration (add_extra_js_url). A camera with no "
                  "login, for an administrator: AnyCam's page for that one card (?embed=<id>) through ingress, "
                  "with an ingress session cookie. Otherwise Home Assistant's picture-entity card, live."],
                 ["B59", "The Reolink NVR / Home Hub entry now carries throttle_type session_time_cap, so "
                  "find_rtsp_path's 25 s socket timeout runs for it. No entry carried the type before."]],
                [1.3 * inch, 5.3 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "930 of 930. New: DD1-DD14 (entity key, the integration "
                  "copy, the token, /api/ha auth and state, pictures, stream relay only, rename and arm, the "
                  "WebSocket events and media address, the Restart button, sensors' values, camera_offline, "
                  "the motion hooks, config.yaml and package, B59)."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244. New: the embedded page shows its camera "
                  "only, also after a login changes its id; the Restart bar."],
                 ["Home Assistant (F12)", verdict("PASS"), "13 of 13 on Home Assistant 2026.10.4 (Python 3.14) and "
                  "13 of 13 on 2026.2.3 (Python 3.13), in WSL, with Home Assistant's own test helpers "
                  "(pytest-homeassistant-custom-component) against a fake AnyCam on 127.0.0.1: discovery makes the "
                  "entry with no form; no AnyCam retries; every card a device with its entities; stream and "
                  "picture from AnyCam; motion, zone and events; the switch; unavailable when AnyCam goes; "
                  "renames both ways; cards and zones removed and added; unload. No deprecation warnings."],
                 ["Field", verdict("NOTED"), "Not run."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>A real Home Assistant OS install.</b> The copy into /homeassistant, the discovery message, "
                    "the restart and the first entry ran only in tests.",
                    "<b>Live video on a dashboard.</b> Home Assistant's own go2rtc reading AnyCam's relay on "
                    "127.0.0.1 was not played; the stream address was tested.",
                    "<b>The AnyCam card in a browser.</b> The ingress cookie, the embedded login and the switch to "
                    "live view after a login ran in no browser.",
                    "<b>The Pi's load</b> with Home Assistant pictures and streams.",
                    "<b>B59 on a Reolink hub.</b> No test device."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"),
                  "The token and the integration copy run in a thread at start; the picture is made in memory."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"),
                  "OSError, ValueError, aiohttp errors; the push loop logs any error and goes on."],
                 ["Part 6 security", "Validate at the boundary", verdict("PASS"),
                  "Token with compare_digest on every /api/ha route, behind B101; the stream is never the "
                  "camera's address with its password; Home Assistant's folder: only custom_components/anycam."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-06."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"),
                  "No names or addresses of the test networks; tests use made-up ones."],
                 ["Rule 10", "Overlays fit", verdict("PASS"),
                  "The Restart bar wraps (flex-wrap); the login frame's height is capped by 100dvh."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ha.py (new)", "D10, D11: install, discovery, notice, token, state push, routes."],
                 ["ha_integration/anycam (new)", "The integration: hub, config flow, camera, binary sensors, "
                  "switch, event, the AnyCam card."],
                 ["anycam_motion.py", "D11 set_armed; motion_started and recording_saved events."],
                 ["camera_discovery.py, page_script.py, anycam_page.py", "Wiring; ?embed; the Restart bar."],
                 ["camera_db.py", "B59 session_time_cap on Reolink NVR / Home Hub."],
                 ["config.yaml, Dockerfile, package_release.py, anycam_modules.py", "Map, discovery, image and "
                  "package carry the integration; version."],
                 ["tests/test_server.py, tests/test_page.mjs, tests/ha (new), tests/run_tests.py",
                  "DD1-DD14; page checks; F12."],
                 ["CHANGELOG.md, CLAUDE.md, docs", "4.4.0; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.0", story(), "anycam-4.4.0-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
