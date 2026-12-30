"""Audit report for AnyCam 5.0.0-rc15 - a close-up that follows.

    python docs/audits/tools/mk-audit-5-0-0-rc15.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc15"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026: 5.0.0-rc14 plus the close-up that follows what moves, because passing "
           "cars were missed.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Where the close-up goes", "Place and size of the movement are measured for every look. Before: once, when it began."],
                 ["How large it is", "2.2 times the size of what moved for the first look, then 1.6. Never less than a third of the "
                  "picture. With nothing moving it widens around the last place."],
                 ["Two moving things", "They take turns, when the smaller one is at least a quarter as large."],
                 ["Plain-sided vehicles", "Front and back count as one thing. This was the fault that kept the close-up out of 5.0.0-rc14."],
                 ["Unchanged", "Every fourth look sees the whole picture. What counts as moving, and every confidence, are the same."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1165 of 1165 on the PC. New: close-up (LA26)."],
                 ["JavaScript page checks", ok, "347 of 347; card 5 of 5."],
                 ["Recordings", ok, "In the cloud, BEFORE the plain-side correction and without Ignore: 46 known recordings, two rounds. "
                  "Vehicles 20 and 19 of 26 (5.0.0-rc13: 15 to 17), people 11 and 12 of 13, animals 6 and 4 of 13, wrong names 6 and 3 "
                  "(2 to 6). A draft with the same rules counted passing cars that had been missed in 26 of 32 tries, 5.0.0-rc13 in 14."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop not held up", ok, "The measurement takes a few milliseconds for each look."],
                 ["Part 6, security", "New addresses", ok, "None."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "No setting is new or changed."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "No overlay changed."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ai.py", "The close-up follows what moves."],
                 ["camera_discovery.py, config.yaml", "The version."],
                 ["tests/test_server.py, CHANGELOG.md", "The checks above and the text."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The recordings were not repeated after the plain-side correction. A calculation on 54 recordings measured 7% of the "
                  "frames with movement differently.",
                  "This version on a Raspberry Pi before publishing."])
    s += [h1("Known limits")]
    s += bullets(["A parcel truck in one known recording is still missed.",
                  "Fast cars that cross the picture between two looks can still be missed."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
