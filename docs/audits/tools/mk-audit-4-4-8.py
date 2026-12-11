"""Audit report for AnyCam 4.4.8 - B111, an MJPEG camera was called H.265 in Enhanced View.

    python docs/audits/tools/mk-audit-4-4-8.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.8 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B111 - tag 4.4.8" % DATE, S_SUB),
         p("Scope chosen by CrystalHeeler on 2026-12-11 (\"Fix the message only\"). On test system B, Enhanced "
           "View of an ESP32 board in Chrome said \"this browser cannot play H.265 video\" and told the user to "
           "use Chrome or Edge. The board sends MJPEG.")]
    s += [h1("Cause, from the 4.4.7 log"),
          table([["Evidence", "Meaning"],
                 ["go2rtc: codecs not matched: video:JPEG => video:VP8, video:VP9, video:H264, video:AV1, "
                  "video:H265, ...", "Left of \"=>\" is the camera (JPEG); right is what the browser can play."],
                 ["_readableLiveError searched the whole text for H265", "It matched the browser's list, so an "
                  "MJPEG camera read as H.265 in any browser that plays H.265."],
                 ["The classic view then played the board at 800x600", "The fallback itself was right; only the "
                  "message was wrong."]],
                [3.3 * inch, 3.3 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["B111", "_readableLiveError (page_script.py) reads only the camera's side, before \"=>\". "
                  "H.265 there keeps the H.265 text and its help; JPEG gives \"this camera sends MJPEG video, "
                  "which live view cannot play\", with no browser advice; anything else keeps the general text."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "954 of 954."],
                 ["JavaScript page checks", verdict("PASS"), "247 of 247. New: B111 MJPEG with H265 in the browser "
                  "list, H.265 camera with a browser list, another codec. C10 checks unchanged and passing."],
                 ["Card", verdict("PASS"), "5 of 5."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>The message on the live page</b> for the ESP32 board is checked after the update on test "
                    "system B, which needs CrystalHeeler's OK."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2", "JavaScript", verdict("PASS"), "No new async code; plain string split and regex."],
                 ["Part 1.18", "Tests first", verdict("PASS"), "Three page checks cover the new branches."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-11."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["page_script.py", "B111."],
                 ["tests/test_page.mjs", "Three B111 checks."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.4.8; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.8", story(), "anycam-4.4.8-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
