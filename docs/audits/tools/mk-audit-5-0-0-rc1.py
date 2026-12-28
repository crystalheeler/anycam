"""Audit report for AnyCam 5.0.0-rc1 (Beta) - Person, Animal and Vehicle labels on recordings (C45).

    python docs/audits/tools/mk-audit-5-0-0-rc1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc1"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - C45 - release candidate for AnyCam (Beta)" % DATE, S_SUB),
         p("AnyCam now recognizes people, animals and vehicles in finished recordings, on the device itself, and "
           "puts the labels at the end of the file name. CrystalHeeler ordered it on 28 December 2026, chose saved "
           "recordings only, the file name form, and the version number.")]
    s += [h1("How it works"),
          table([["Part", "Behaviour"],
                 ["Model", "YOLOv9 Small, 448 x 448, from MultimediaTechLab/YOLO (MIT licence, shipped with it). "
                  "ONNX Runtime 1.32.0 and NumPy 2.4.6."],
                 ["What it looks at", "4 pictures of every recording file. A label needs 40% certainty. A vehicle "
                  "in the same place in all pictures is parked and gets no label."],
                 ["File name", "-person, or -animal,person for more than one, in alphabetical order, after -partNN."],
                 ["Load", "One separate process at the lowest priority on 2 threads. It ends after a minute without "
                  "work. No labels at 75 C or more."],
                 ["When it fails", "The recording is always kept, with its plain name. After a crash or a hang it "
                  "pauses for 10 minutes. After 15 minutes in line a recording goes on without labels."],
                 ["Uploads and recording_saved", "They wait for the final name. The waiting line survives a "
                  "restart, and Overwrite does not delete a file that waits for its upload."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Accuracy of the shipped code"),
          p("Run on test system B's own recordings, on a PC, with the add-on's own files."),
          table([["Recordings", "Result"],
                 ["22 with people", "22 labelled person, also the 4 dark ones"],
                 ["19 with moving vehicles by day", "18 labelled vehicle"],
                 ["9 with vehicles in the dark", "2 labelled vehicle; most were distant headlights"],
                 ["The other recordings of the 127", "1 wrong person label, 2 wrong vehicle labels"],
                 ["20 with animals", "3 labelled animal; many are small, distant or blurred"]],
                [2.6 * inch, 4.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates; the model file on GitHub matches its checksum."],
                 ["Python integration", verdict("PASS"), "1013 of 1013; 21 new for C45."],
                 ["JavaScript page checks", verdict("PASS"), "299 of 299."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch]),
          p("Found and fixed on the way: a parked car that the model was a little less sure of in one picture "
            "counted as moving (12 wrong labels in the 127 recordings). Faint finds now count for that comparison.")]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", verdict("PASS"), "Decoding and the model run "
                  "in another process; folder reads in a thread; every wait has a limit."],
                 ["Part 2, errors", "No lost recording or upload", verdict("PASS"), "Crash, hang, unreadable file, "
                  "deleted file and restart are tested."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "No new endpoint. No picture leaves the "
                  "device. The model file is checked by SHA-256 when the add-on is built."],
                 ["Dependencies", "Least external software", verdict("PASS"), "Two packages, needed for the model. "
                  "OpenCV was avoided: ffmpeg scales the pictures."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No layout change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_labels.py (new)", "The waiting line, the rules, the file names."],
                 ["anycam_label_worker.py (new)", "The recognition process."],
                 ["anycam_motion.py, anycam_ha.py", "Finished recordings go to the line first; the event has labels."],
                 ["anycam_zones.py, anycam_disk.py", "Zones and Overwrite know the new names."],
                 ["anycam_storage.py", "The list no longer fails when a file is renamed or deleted meanwhile."],
                 ["config.yaml, run.sh, translations", "Object Recognition: Label Recordings, on by default."],
                 ["Dockerfile, www/yolov9-LICENSE.txt", "The packages, the model and its licence."],
                 ["verify_release.py, tests/test_server.py", "The model's checksum; 21 checks."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The finished add-on image on a Raspberry Pi: that is what this release candidate is for. The model, "
                  "the packages and the load were measured there in a test container made from 4.7.4.",
                  "An Intel or AMD system (amd64).",
                  "Whether the smoothness of live view changes while labels are made."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
