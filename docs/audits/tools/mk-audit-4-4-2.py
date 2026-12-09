"""Audit report for AnyCam 4.4.2 — B105.

    python docs/audits/tools/mk-audit-4-4-2.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.2 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B105 - tag 4.4.2" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-08: the AnyCam card hides itself when its camera is removed, "
           "and shows a note in the dashboard's edit mode. CrystalHeeler saw two \"Entity not found\" boxes after "
           "removing two cards in AnyCam on test system B.")]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["B105", "anycam-card.js: with no state for its entity, the card sets its own hidden property and "
                  "fires card-visibility-changed. Home Assistant's hui-card then hides its box (display none), the "
                  "path its visibility conditions use, so no gap is left (frontend hui-card.ts, _updateVisibility). "
                  "In edit mode (preview / editMode, which hui-card sets) the card shows a note with the entity id. "
                  "A camera that comes back clears hidden and draws the card again."],
                 ["Integration 1.0.1", "The card file is loaded with the integration's version in its address; the "
                  "new version makes browsers load the new file, and AnyCam copies the integration and asks for one "
                  "Home Assistant restart."]],
                [1.3 * inch, 5.3 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Card behaviour (new)", verdict("PASS"), "5 of 5 (tests/test_card.mjs): live when present; "
                  "hidden with no box when removed, with the event; the note in edit mode; hidden again after; "
                  "shown again when the camera returns."],
                 ["Python integration", verdict("PASS"), "935 of 935."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244."],
                 ["Home Assistant (F12)", verdict("PASS"), "13 of 13 on Home Assistant 2026.10.4."],
                 ["Field (partial)", verdict("PASS"), "On test system B's Cameras view (Home Assistant 2026.12.1), "
                  "the same hide step run in the page on the two \"Entity not found\" cards removed both boxes with "
                  "no gap. The new card file itself was not run there."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>The new card file in Home Assistant.</b> Only its hide step was run in the page.",
                    "<b>Home Assistant's sections view.</b> The check used the classic (masonry) view."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2", "JavaScript async hygiene", verdict("PASS"), "No new awaits; one event, no timers."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-08."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses of the test networks."],
                 ["Rule 10", "Overlays fit", verdict("PASS"), "The note is plain text that wraps."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["ha_integration/anycam/frontend/anycam-card.js", "B105."],
                 ["ha_integration/anycam/manifest.json, const.py", "Integration 1.0.1."],
                 ["tests/test_card.mjs (new), tests/run_tests.py, tests/ha", "Card checks; version from the manifest."],
                 ["config.yaml, CHANGELOG.md, docs", "4.4.2; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.2", story(), "anycam-4.4.2-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
