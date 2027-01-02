"""Audit report for AnyCam 5.0.0-rc18 - more AI models, confidences for each model.

    python docs/audits/tools/mk-audit-5-0-0-rc18.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc18"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 2 January 2027: 5.0.0-rc17 plus the trained and untrained models to choose from, "
           "and separate confidence settings for each model.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Model menu", "NanoDet 320, NanoDet 320 (trained), LibreYOLO26 Nano, LibreYOLO26 Nano (trained), NanoDet 416, "
                  "YOLOX-Tiny. The model in use stays chosen."],
                 ["Trained models", "Not in AnyCam, its package or any download. Shown only where their two files lie in the "
                  "add-on's ai-models folder. The folder survives updates and recording uploads do not read it."],
                 ["Confidence", "One set of sliders for each model. At the update all models start with the present positions; "
                  "trained NanoDet with Person and Vehicle at 50%, trained LibreYOLO26 Nano at 65%."],
                 ["While a model is asked for or downloading", "The sliders rest, so a change cannot go to the wrong model."],
                 ["Unchanged", "Tracking, movement, zones, recording, naming, alerts and all other settings."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Same finds as in the training test"),
          p("AnyCam's own model process looked at the 377 unseen stills of the training test, shrunk to 960x480 as in live "
            "detection. Each cell: people, vehicles, animals found / false names."),
          table([["Model", "Confidence", "Training test", "AnyCam"],
                 ["NanoDet 320", "40%", "95, 176, 0 / 15", "98, 183, 0 / 15"],
                 ["NanoDet 320 (trained)", "52%", "180, 413, 4 / 15", "181, 410, 4 / 14"],
                 ["LibreYOLO26 Nano", "39%", "135, 249, 0 / 13", "134, 243, 0 / 20"],
                 ["LibreYOLO26 Nano (trained)", "64%", "191, 402, 4 / 14", "188, 400, 4 / 13"]],
                [2.1 * inch, 0.9 * inch, 1.8 * inch, 1.8 * inch]),
          p("Of 1,979 finds with a score of 0.5 or more, AnyCam made 1,978 as well. NanoDet 416 and YOLOX-Tiny run the same "
            "code as before.")]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1231 of 1231 on the PC."],
                 ["JavaScript page checks", ok, "363 of 363; card 5 of 5."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6, security", "Downloads", ok, "The new model comes from a fixed address and is checked by SHA-256. A model "
                  "without an address cannot be downloaded."],
                 ["Dependencies", "Least external software", ok, "No new program. One new model file, Apache 2.0, with its notice."],
                 ["Settings", "Kept over the update", ok, "Tested with settings of 5.0.0-rc17: nothing else changes."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names, addresses or trained models."],
                 ["Rule 10", "Overlay fit", ok, "Two longer menu entries and one more sentence; the window scrolls as before."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ai_setup.py", "The models, the folder for trained ones, a set of confidences for each model."],
                 ["anycam_ai_worker.py", "Reads LibreYOLO26's answers."],
                 ["anycam_ai.py, page_script.py, anycam_page.py", "The menu, the sliders, the notice when a trained model's files are gone."],
                 ["www/ai-LICENSES.txt, README.md", "LibreYOLO26's licence and notice."],
                 ["verify_release.py, tests, CHANGELOG.md", "The checks and the text."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["LibreYOLO26 Nano's speed on a Raspberry Pi, trained or not.",
                  "The trained models on live video. The comparison above is on stills, and the confidence levels were picked on "
                  "those same stills, so expect somewhat less live."])
    s += [h1("Known limits")]
    s += bullets(["Both trained models are still weak with animals and slightly worse than the untrained ones with the other types.",
                  "Excavators are not learned yet.",
                  "Going back to 5.0.0-rc17 keeps only the confidences of the model in use, and a model that version does not know "
                  "becomes NanoDet 320."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
