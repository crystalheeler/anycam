"""Audit report for AnyCam 5.0.0-rc14 - ignore, lost recordings.

    python docs/audits/tools/mk-audit-5-0-0-rc14.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc14"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026: ignoring what the AI gets wrong, and "
           "recordings that were lost.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Ignore", "Click a wrong box in the player and choose Ignore. That type no longer counts there on that camera, when "
                  "both boxes share at least 40% of the place they take up together. Up to 30 for each camera, removable in its settings."],
                 ["Slow recorder", "Up to 64 MB of video per camera wait in memory. When they are full, another recorder goes on."],
                 ["Recorder that ends", "It is replaced. After three in a row that quit within 15 seconds the recording is given up, "
                  "the card stops showing REC, and the next movement starts a new one."],
                 ["Sound", "A camera that announces sound but sends none is recorded without sound."],
                 ["End of a recording", "A slow recorder has 60 seconds to finish its file instead of 15. New movement meanwhile continues it."],
                 ["Log", "Each lost or incomplete recording has its own line. The false warning that no file was written is gone."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1158 of 1158 on the PC. New: ignore, recorders (RL)."],
                 ["JavaScript page checks", ok, "347 of 347; card 5 of 5."],
                 ["Recorders", ok, "In the cloud, by themselves: a slow recorder, one that ends, sound without data."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop not held up", ok, "Recorders are fed by a task of their own."],
                 ["Part 6, security", "New addresses", ok, "/api/ignored checks type, box, picture size and format."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "The list of ignored things is new and starts empty."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "Checked by the release gate."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ignore.py (new)", "What the user chose to ignore."],
                 ["anycam_ai.py", "Ignored finds are taken out."],
                 ["anycam_motion.py, anycam_snap.py", "Recorders are fed, replaced and finished; the ignore list is saved."],
                 ["page_script.py, anycam_page.py", "Ignore in the player and in the camera's settings."],
                 ["camera_discovery.py, anycam_modules.py, Dockerfile, config.yaml", "The new file, the version, stopping."],
                 ["verify_release.py, tests, CLAUDE.md, CHANGELOG.md", "The checks above and the texts."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The two changes together on real recordings. CrystalHeeler asked for no more test runs.",
                  "Ignore on a waving flag in the running program: its 40% was calculated from saved boxes.",
                  "This version on a Raspberry Pi before publishing."])
    s += [h1("Known limits")]
    s += bullets(["A real person of about the same size in the same spot as something ignored is ignored too.",
                  "Passing cars can still be missed. A close-up that follows them was left out: its check failed for a large vehicle with a plain side.",
                  "When 64 MB wait and another recorder takes over, some seconds may be missing."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
