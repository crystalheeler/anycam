"""Audit report for AnyCam 5.0.0-rc8 - motion wakes an AI, and the AI decides (C48).

    python docs/audits/tools/mk-audit-5-0-0-rc8.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc8"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - C48 - before publishing" % DATE, S_SUB),
         p("Motion detection wakes an AI, and the AI decides what is recorded and how it is named. It is off until "
           "it is turned on in the page's new AI window. CrystalHeeler ordered the build, its features, the object "
           "categories and the installation on test system A on 29 December 2026.")]
    s += [h1("How it works"),
          table([["Part", "Behaviour"],
                 ["Waking", "The motion engine wakes the AI and passes on where the movement is. A second, finer look "
                  "also wakes it for something small that keeps moving. Both follow the sensitivity setting; no "
                  "number changed its meaning."],
                 ["Looking", "First at a frame from about a second before, then at the newest frames, in turn over the "
                  "whole picture and close to the movement. An object counts when it was found several times, once "
                  "with 48% certainty or more, and moved."],
                 ["Recording", "With Save Raw Detections on, it starts at the movement; without anything recognized the "
                  "file goes to Raw detections in the camera's folder. Off: it starts when something is recognized. "
                  "The seconds before are in it both ways."],
                 ["4K-only cameras", "Motion detection records, and the same model checks the file afterward."],
                 ["Models", "NanoDet 320 (default), NanoDet 416, YOLOX-Tiny, on ncnn. Not in the add-on: downloaded "
                  "once, about 30 MB, after the user agreed. Fixed addresses, each file checked by SHA-256."],
                 ["When it fails", "The motion engine records everything, as without the AI. A recording the AI could "
                  "not judge is kept."],
                 ["Overload", "The AI uses fewer processes and frames; a notice shows only while it lasts."],
                 ["Removed", "YOLOv9 and ONNX Runtime, and the files ONNX Runtime left on the device."]],
                [1.4 * inch, 5.2 * inch])]
    s += [h1("Tried on known recordings"),
          p("46 recordings of test system A, played in real time as 960 x 480 streams at 7 frames a second through the "
            "complete detector, recorder and AI, three at once, on a cloud computer. They were picked because "
            "earlier tests missed or mistook many of them, so they are harder than usual. This is not the Raspberry Pi."),
          table([["Sensitivity", "People", "Moving vehicles", "Animals", "False labels", "Raw files"],
                 ["100", "12 of 13", "14 of 26", "1 of 13", "0", "9"],
                 ["90", "12 of 13", "15 of 26", "0 of 13", "1 (vehicle)", "7"]], [1.5 * inch, 1.0 * inch, 1.0 * inch, 1.0 * inch, 1.1 * inch, 1.0 * inch]),
          p("The insect at the lens (a bee) woke the AI at both. The AI turned it down each time, "
            "and it made no file.")]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "8 of 8, on the PC."],
                 ["Python integration", verdict("PASS"), "1048 of 1048 on the PC (1050 on Linux); the label checks replaced by LA1 to LA16."],
                 ["JavaScript page checks", verdict("PASS"), "313 of 313; 7 new for the AI window."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 with Home Assistant 2026.10.4."],
                 ["Real download", verdict("PASS"), "Python 3.11 with only the add-on's packages: NanoDet and its program "
                  "downloaded, checked, started and answered. YOLOX-Tiny from its release file."],
                 ["Browser", verdict("PASS"), "Chrome at 1366 x 768, 375 x 812 and 812 x 375: the window, the question, "
                  "Cancel, Download, off and on again, the boxes, the Storage tab."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", verdict("PASS"), "The models run in other "
                  "processes at the lowest priority; unpacking and folder work in threads; every wait has a limit."],
                 ["Part 2, errors", "No lost recording", verdict("PASS"), "A dead process, a file that cannot be read, "
                  "a wrong download and a busy processor are tested."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "Two new endpoints behind Home Assistant's "
                  "login. They change settings and start only the fixed downloads. No picture leaves the device."],
                 ["Dependencies", "Least external software", verdict("PASS"), "ncnn and NumPy, only when the AI is on. "
                  "ncnn 1.0.20261020 was checked for connections of its own: none."],
                 ["Licences", "Credit", verdict("PASS"), "www/ai-LICENSES.txt and the README."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "The AI window fits all three screens and scrolls inside."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ai.py (new)", "Waking, following, deciding, names, raw detections, load, File AI."],
                 ["anycam_ai_setup.py (new)", "The settings, the models, the download."],
                 ["anycam_ai_worker.py (new)", "The process a model runs in."],
                 ["anycam_tracker.py (new)", "Follows objects from frame to frame."],
                 ["anycam_labels.py, anycam_label_worker.py", "Deleted, with the YOLOv9 model and its licence."],
                 ["anycam_motion.py", "Hands movement to the AI; the detector also keeps frames for it."],
                 ["anycam_page.py, page_script.py", "The AI window, the follow-boxes, the raw folder in Storage."],
                 ["anycam_storage.py, anycam_disk.py", "The raw folder in the list and in Overwrite."],
                 ["config.yaml, run.sh, translations", "The Object Recognition section is gone."],
                 ["Dockerfile, verify_release.py", "Nothing for the AI in the image; the download list is verified."],
                 ["tests", "The label checks replaced by checks of the AI."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The finished add-on on a Raspberry Pi. Test system A is its first real run; earlier test code with the "
                  "same models ran there.",
                  "More than two cameras with motion at once on a Raspberry Pi 4 with this version. In an earlier test "
                  "six at once overloaded it: frames arrived late and 2 recordings were damaged.",
                  "Carried objects, sports and electronics on real recordings.",
                  "Many kinds of insects: the recordings hold one bee."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
