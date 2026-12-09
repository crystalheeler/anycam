"""Audit report for AnyCam 4.4.1 — B102, B103, run.sh.

    python docs/audits/tools/mk-audit-4-4-1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.1 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B102, B103, run.sh - tag 4.4.1" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-08, after a field check of 4.4.0 on test systems A and B in "
           "Home Assistant 2026.12: the integration was loaded on both; AnyCam's icon was red on both; Home "
           "Assistant's still pictures said \"No picture right now\" on test system B.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B102", "The Restart button's call to homeassistant.restart lost its connection as Home Assistant "
                  "restarted; anycam_ha did not catch aiohttp's error, and aiohttp logged \"Error handling request\". "
                  "_ha_call now catches aiohttp.ClientError and TimeoutError for the restart and the notices. The "
                  "icon (/api/logs) now counts errors and warnings of the last hour only: one error had stayed among "
                  "the last 50 entries for days."],
                 ["B103", "go2rtc's frame.jpeg gave no picture from the DVR's 4K H.265 main streams. A Home "
                  "Assistant picture is now one ffmpeg frame, 640 wide, of the camera's smallest measured stream "
                  "(_card_snap_stream, else the main stream), read through AnyCam's go2rtc relay, never from the "
                  "camera itself; one ffmpeg per camera at a time, the picture kept 5 s, 15 s limit."],
                 ["run.sh", "bashio::app.ingress_entry replaces the deprecated bashio::addon.ingress_entry."]],
                [1.0 * inch, 5.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "935 of 935. New: EE1 (Restart answers OK when Home "
                  "Assistant drops the connection), EE2 (picture from the sub-stream through the relay, kept 5 s), "
                  "EE3 (no relay: placeholder, no ffmpeg), EE4 (an error older than an hour does not colour the "
                  "icon), EE5 (run.sh). Y13 moved to current times."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244."],
                 ["Home Assistant (F12)", verdict("PASS"), "13 of 13 on Home Assistant 2026.10.4."],
                 ["Field", verdict("NOTED"), "The causes were seen on test systems A and B with 4.4.0; the fixes "
                  "were not run there."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>B103 on the Pi.</b> The ffmpeg frame from the relay ran only against stand-ins.",
                    "<b>bashio::app on an older Supervisor.</b> The container's own bashio named it as the "
                    "replacement in its warning."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"), "ffmpeg runs as an asyncio subprocess."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"), "aiohttp.ClientError, TimeoutError, OSError."],
                 ["Part 6 security", "No new outside connection", verdict("PASS"),
                  "Pictures read AnyCam's relay on 127.0.0.1 only."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-08."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses of the test networks."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ha.py", "B102 _ha_call; B103 picture_source, _one_frame, made_picture."],
                 ["anycam_snap.py", "B102 the icon's hour (STATUS_WINDOW_S)."],
                 ["run.sh", "bashio::app."],
                 ["tests/test_server.py", "EE1-EE5; Y13."],
                 ["config.yaml, CHANGELOG.md, docs", "4.4.1; the plan; the dashboard guide."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.1", story(), "anycam-4.4.1-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
