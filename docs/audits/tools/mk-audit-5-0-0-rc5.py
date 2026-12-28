"""Audit report for AnyCam 5.0.0-rc5 (Beta) - detection zones on a phone.

    python docs/audits/tools/mk-audit-5-0-0-rc5.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc5"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - detection zones on a phone - release candidate for AnyCam (Beta)" % DATE, S_SUB),
         p("CrystalHeeler reported that on a phone Show zones was missing and the Detection zones window could not be "
           "closed. 4.7.4 has the same problems. This build is 5.0.0-rc4 plus these fixes; recognition is unchanged.")]
    s += [h1("What changed"),
          table([["Before", "Now"],
                 ["Show zones was hidden on screens up to 700 pixels wide", "Shown on every screen"],
                 ["Folded, the zones window had no way to close it, and the fold is remembered", "An X in the title bar; with unsaved changes it asks for Done or Cancel"],
                 ["Done and Cancel were below a long list of zones", "They stay at the bottom of the window"],
                 ["The outlines kept the old shape when the stream changed", "They follow the picture"],
                 ["On a phone the window opened over Enhanced View's bar", "It opens above it"]],
                [3.3 * inch, 3.3 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Python integration", verdict("PASS"), "1045 of 1045; 2 new."],
                 ["JavaScript page checks", verdict("PASS"), "306 of 306; 5 new."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["The page in Chrome", verdict("PASS"), "With a test picture that changes from 1920x1080 to 960x480, before and after the fix."],
                 ["Home Assistant integration", verdict("PASS"), "Run on the PC before publishing."],
                 ["Release gate", verdict("PASS"), "All 8 checks, run on the PC before publishing."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2 JavaScript", "Listeners", verdict("PASS"), "One listener on the document, added once; it does nothing while no outlines show."],
                 ["Part 4 CSS", "Style braces, screen units", verdict("PASS"), "Checked in the built page."],
                 ["6.2 Dependencies", "Least external software", verdict("PASS"), "No new package."],
                 ["Rule 9 (privacy)", "Whole change", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "360x690, 375x812, 812x375 and 1366x768 with 6 zones: X, Done and Show zones in view."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_page.py", "The X, the Show zones rule, Done and Cancel in view."],
                 ["page_script.py", "The X's action, the window's place on a phone, the outlines."],
                 ["tests/", "7 new checks."]],
                W_FILES)]
    s += [h1("Not done or not tested")]
    s += bullets(["The Home Assistant app on a real phone: that is what this release candidate is for."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
