"""Audit report for AnyCam 5.0.0-rc12 - one rule for movement.

    python docs/audits/tools/mk-audit-5-0-0-rc12.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc12"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026: anything recognized that moves counts, however little, and is "
           "followed until it is gone. What never moves never counts.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Movement", "One rule for live AI, once-a-second looks and File AI: the picture changed in at least 15% of "
                  "the object's box within 10 seconds. The rules about distance, growth, number of looks, parked cars and "
                  "the place of the motion are gone. One look at the confidence is enough."],
                 ["Something in front", "What another moving object covers is not compared."],
                 ["Following", "A find below the confidence continues an object only for 2 seconds and where the boxes "
                  "overlap by half. After that it only says that the object is still at its last sure place, and draws nothing."],
                 ["Memory", "What moved is remembered for 60 seconds at its place."],
                 ["Standing still", "A recording pauses after 60 seconds without movement, vehicles too (10 before)."],
                 ["Giving up", "With nothing that counts, the AI gives up after 4 seconds. Before, it could wait up to 20 "
                  "seconds for a find it was unsure of."],
                 ["Player and live view", "No dashed boxes. A box moves between checks at most 1 second apart. Boxes are "
                  "drawn 0.2 instead of 0.7 seconds early."],
                 ["B120", "The computer AnyCam runs on gets a card only when video plays or a login is asked for."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1117 of 1117 on the PC. New: LA2, LA9, LA20 and LA24 for the rule and the following; LB1 to LB13 for B120."],
                 ["JavaScript page checks", ok, "335 of 335; card 5 of 5."],
                 ["Known recordings", ok, "46 difficult recordings as live streams through the real detector, recorder and AI, "
                  "on a cloud computer. Found: people 11 of 13, vehicles 19 of 26, animals 5 of 13. Wrong names: person 0, "
                  "vehicle 1, animal 2. The last full run with an older version (5.0.0-rc9, person 35% instead of 45%) gave 12, 18 and 3, "
                  "with 6, 8 and 1 wrong."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", ok, "Comparisons run in Pillow, only for sure finds."],
                 ["Part 2, errors", "No lost recording", ok, "What the AI cannot judge is kept for File AI, as before."],
                 ["Part 6, security", "What is exposed", ok, "Nothing new."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "No setting is new or changed."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "No overlay changed its size."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_tracker.py, anycam_ai.py", "The rule, the following, the memory, File AI."],
                 ["page_script.py, anycam_page.py", "No dashed boxes, shorter gliding."],
                 ["anycam_scan.py", "B120."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md", "The version."],
                 ["tests", "The checks above."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["This version on a Raspberry Pi before publishing.",
                  "The real program on the recordings that led to this change; there the rule was only calculated from saved finds.",
                  "B120 with the real camera add-on."])
    s += [h1("Known limits")]
    s += bullets(["What moves in place counts, for example a flag taken for a person.",
                  "Shadows, headlights or a door moving across something still can make it count."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
