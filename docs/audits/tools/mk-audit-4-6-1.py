"""Audit report for AnyCam 4.6.1 - B112, MJPEG when no format is stored.

    python docs/audits/tools/mk-audit-4-6-1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.6.1 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B112 - tag 4.6.1" % DATE, S_SUB),
         p("Found while checking 4.6.0 on test system B: one ESP32 board had no stored format (AnyCam clears it "
           "after five empty reads), so the page did not ask for MJPEG and its card used the add-on's snapshots.")]
    s += [h1("Measurement"),
          table([["Check", "Result"],
                 ["Board with stored MJPEG, 4.6.0", "Enhanced View 800x600, 8 pictures a second, MJPEG mode; card "
                  "in MJPEG mode."],
                 ["Board with no stored format, 4.6.0", "Card on snapshots; the add-on decoded its RTSP stream."],
                 ["Same board, player mode webrtc,mse,mjpeg", "MSE: codecs not matched, JPEG; the player switched to "
                  "MJPEG before the errors reached the page; 36 pictures in 9 s, 800x600."]],
                [2.6 * inch, 4.0 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["_liveModeFor", "No known codec: 'webrtc,mse,mjpeg'; known: 'webrtc,mse' as before."],
                 ["Errors", "Enhanced View and cards ignore the MSE and WebRTC codec errors once the MJPEG "
                  "fallback has started."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "937 of 937."],
                 ["JavaScript page checks", verdict("PASS"), "268 of 268; new B112 check."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 on 2026.10.4."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.18", "Measure first", verdict("PASS"), "The fallback was tried live before the change."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No layout change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["page_script.py", "_liveModeFor; MJPEG fallback in Enhanced View and cards."],
                 ["tests/test_page.mjs", "B112 check; mode strings."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.6.1; the plan."]],
                W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.6.1", story(), "anycam-4.6.1-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
