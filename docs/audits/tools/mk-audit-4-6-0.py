"""Audit report for AnyCam 4.6.0 - C21, the classic engine removed; MJPEG plays directly.

    python docs/audits/tools/mk-audit-4-6-0.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.6.0 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - C21 - tag 4.6.0" % DATE, S_SUB),
         p("Second stage of the plan CrystalHeeler chose on 2026-12-11 (\"Staged: A in 4.5.0, B in 4.6.0\"). "
           "CrystalHeeler also found the 4.5.0 fallback wording meaningless: MJPEG is the ESP32 boards' full "
           "quality, the browser plays it, and nothing should be converted. 4.6.0 plays MJPEG directly and "
           "removes the add-on's full-size decode for Enhanced View.")]
    s += [h1("Measurement before the build"),
          table([["Check", "Result"],
                 ["go2rtc in the add-on, player's mjpeg mode, CamProxy board", "0 pictures in 15 s, no error: "
                  "AnyCam's go2rtc config listed no mjpeg module, so the request was ignored."],
                 ["go2rtc 1.9.14 (same build) on the owner's PC, mjpeg module on", "29 pictures in 9 s over the "
                  "WebSocket (about 17 KB each) from the board's RTSP stream; 35 from its HTTP stream."],
                 ["MSE mode, same stream", "\"codecs not matched: JPEG => H264\", as in 4.5.0."]],
                [2.8 * inch, 3.8 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["go2rtc", "The mjpeg module joins the module allowlist."],
                 ["Player", "Enhanced View and cards ask for mjpeg mode when the stream is MJPEG. Each picture "
                  "becomes the player's poster; AnyCamVideo counts them for the first frame, the rate and the "
                  "size."],
                 ["Levels", "An MJPEG stream is a quality level. A profile saved without details takes the "
                  "camera's measured codec and size."],
                 ["Removed", "native_res snap_loop, adaptive ladder, B51 Quality Switch and its endpoint, "
                  "adaptive_quality option, focus headers, _startFocusPoll and the Smoother stream switch."],
                 ["Last resort", "Only H.265 a browser cannot play with no H.264 stream: the card's snapshots, "
                  "the bar reading \"Snapshots\" and a plain message."],
                 ["Wording", "No \"Basic\", \"Full-quality\" or \"converted\" text; MJPEG errors name go2rtc."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "937 of 937. Classic-engine tests (Y3, Y8, AN5, AN6, AO5, "
                  "P1, X2 to X4) replaced by checks that the engine is gone; new P0 (mjpeg module, board levels)."],
                 ["JavaScript page checks", verdict("PASS"), "267 of 267. [Q] rewritten for snapshots; C21 checks "
                  "for MJPEG levels and picture counting."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 on 2026.10.4."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested before release"),
          *bullets(["<b>MJPEG through the add-on's go2rtc in a browser</b>: checked after the update on test "
                    "system B (CrystalHeeler's standing permission for 4.5.0 and 4.6.0).",
                    "<b>The snapshot fallback on a real browser without H.265</b>: covered by the page checks only."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2", "JavaScript async", verdict("PASS"), "The snapshot poll checks its session after "
                  "every await."],
                 ["Part 1.18", "Measure first", verdict("PASS"), "The cause was measured before the fix."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-11."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No new overlay; the Smoother stream switch is gone "
                  "from the bar."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_snap.py, anycam_focus.py, anycam_motion.py", "The full-size engine removed."],
                 ["anycam_go2rtc.py", "mjpeg module; levels take the camera's details."],
                 ["page_script.py, anycam_page.py", "mjpeg mode, picture counting, snapshot fallback, wording."],
                 ["camera_discovery.py, config.yaml, run.sh, translations/en.yaml", "4.6.0; adaptive_quality "
                  "removed."],
                 ["tests, CHANGELOG.md, docs", "Updated tests; the plan and ticket details."]],
                W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.6.0", story(), "anycam-4.6.0-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
