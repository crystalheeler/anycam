"""Audit report for AnyCam 5.0.0-rc13 - brightness is not movement.

    python docs/audits/tools/mk-audit-5-0-0-rc13.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc13"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026, after parked vehicles counted as moving because the camera "
           "adjusted its brightness.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Brightness", "Dark and light places change by different amounts when a camera adjusts. AnyCam measures "
                  "how much each did in the whole picture, without the places other moving objects cover, and takes that "
                  "out before it compares. An edge may then also shift by one cell of the comparison picture (320 x 160)."],
                 ["Same light", "Nothing changes: the comparison of 5.0.0-rc12 decides, so moving a little is enough."],
                 ["Following", "The box of something that moves only goes to a new place when the picture changed there. "
                  "Before, it could jump onto a parked vehicle that the AI had missed for 2 seconds."],
                 ["The rule", "Unchanged: 15% of the object's box within 10 seconds, no distance and no special cases."],
                 ["After an update", "An open page loads again by itself, once for each version. While a recording, a live "
                  "view, a window or another tab is open it shows a bar with a Reload button."],
                 ["New installs", "Sports starts at a confidence of 20% instead of 50%. Existing installs keep theirs."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1122 of 1122 on the PC. New: LA25, brightness, edges, sitting people and boxes that jump."],
                 ["JavaScript page checks", ok, "338 of 338; card 5 of 5. New: PU1 to PU3, the page after an update."],
                 ["Known recordings", ok, "46 difficult recordings as live streams through the real detector, recorder and AI, on a cloud "
                  "computer. Found: people 11 of 13, vehicles 18 of 26, animals 6 of 13. Wrong names: person 0, vehicle 2, "
                  "animal 3. 5.0.0-rc12 had 11, 19 and 5, with 0, 1 and 2 wrong. The one vehicle fewer is chance: in "
                  "four more runs each, both versions found it twice."],
                 ["The reported event", ok, "The recording with the parked vehicles, through the real program: they never counted. The boxes saved by "
                  "the Raspberry Pi, played through both versions: the truck counted in 323 of 327 checks before, in none now; "
                  "the car across the street in 167 of 323 before, in none now; a pickup in 183 of 183 before, in 43 now."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop not held up", ok, "The brightness is worked out only when the quick comparison finds a change."],
                 ["Part 6, security", "What is exposed", ok, "/api/logs also names AnyCam's version."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "Only the start value for new installs changed."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "The new bar fits 375 x 812, 812 x 375 and 1366 x 768."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_tracker.py", "The comparison and the following."],
                 ["verify_release.py", "Rule 10 also checks the new bar."],
                 ["anycam_ai_setup.py", "The start value for sports."],
                 ["page_script.py, anycam_page.py, anycam_snap.py", "The page notices an update."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md", "The version."],
                 ["tests", "The checks above."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["This version on a Raspberry Pi before publishing."])
    s += [h1("Known limits")]
    s += bullets(["While a camera adjusts its brightness, something small that moves very little may count a second or two later.",
                  "Something still can count after a vehicle filled the whole picture or passed in front of it: a mailbox then counted as a person."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
