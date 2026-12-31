"""Audit report for AnyCam 5.0.0-rc17 - cameras that turn, connection light, stuck streams.

    python docs/audits/tools/mk-audit-5-0-0-rc16.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc17"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026: 5.0.0-rc16 plus fixes for cameras that turn, found in its first evening.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["The camera's own reports", "A Hikvision that sends AnyCam on to its encrypted address now gets the login there. "
                  "In 5.0.0-rc16 it was never sent, and the camera answered HTTP 401."],
                 ["Small turns", "Noticed through the camera's reported position once that login works. No code of its own."],
                 ["On-screen text", "Bright letters that come, go or change (a view's name, the clock) no longer count as movement. "
                  "Only on a camera with 'This camera turns' on. Anything else that changes beside or behind them still counts."],
                 ["Unchanged", "Recorded video, pictures and everything visible: the new code only reads frames that were already "
                  "decoded for detection. Cameras without the switch."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1224 of 1224 on the PC."],
                 ["JavaScript page checks", ok, "358 of 358; card 5 of 5."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6, security", "Logins", ok, "Only digests are sent, and only to the camera's own address. A refused login is not tried again."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "No setting changed or added."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "No page change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ptz.py", "The login after the redirect; on-screen text."],
                 ["anycam_ai.py, anycam_motion.py", "They ask whether text is all that changed."],
                 ["camera_discovery.py, config.yaml", "The version."],
                 ["tests, CHANGELOG.md", "The checks and the text."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The login against the real camera, before publishing.",
                  "The text part on a real camera's text; it was tried on drawn letters."])
    s += [h1("Known limits")]
    s += bullets(["Black text, and white text on a very bright background, may still count as movement.",
                  "Something that appears in an instant, looks like a line of white letters and then stands still is left out."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
