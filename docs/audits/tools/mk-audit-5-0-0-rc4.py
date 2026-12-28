"""Audit report for AnyCam 5.0.0-rc4 (Beta) - live recognition.

    python docs/audits/tools/mk-audit-5-0-0-rc4.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc4"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - live recognition - release candidate for AnyCam (Beta)" % DATE, S_SUB),
         p("5.0.0-rc1 and 5.0.0-rc2 looked at saved recordings. CrystalHeeler wants recognition to be part of motion "
           "detection. This build looks live during the motion and never goes back over saved files. "
           "5.0.0-rc3 was not published.")]
    s += [h1("What changed"),
          table([["Before", "Now"],
                 ["4 pictures of each saved file, one file after another", "The live picture, from the first motion until it ends"],
                 ["The whole picture", "The area where detection is set, and a close-up of what moves at full size"],
                 ["A find anywhere gave a label", "Only a find inside the zones that are on counts; without zones, the whole picture"],
                 ["Uploads and recording_saved waited for the labels", "The file is named as it closes; nothing waits"],
                 ["-", "Home Assistant event object_detected during the motion; the card shows it next to REC"],
                 ["-", "Setting Keep Recordings Without a Recognized Object, on by default"]],
                [3.0 * inch, 3.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Python integration", verdict("PASS"), "1043 of 1043; the recognition tests are new."],
                 ["JavaScript page checks", verdict("PASS"), "301 of 301."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["The real model", verdict("PASS"), "10 simulated 4K streams, H.265 and H.264, from the recording buffer to the finds."],
                 ["Home Assistant integration", verdict("PASS"), "Run on the PC before publishing."],
                 ["Release gate", verdict("PASS"), "All 8 checks, run on the PC before publishing."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["1.4 Async", "Event loop never blocked", verdict("PASS"), "Decoding and the model run in their own process."],
                 ["1.10 Errors", "A failure never costs a recording", verdict("PASS"), "Tested: unreadable picture, crash, hang, hot processor. Such a recording is kept also when the new setting is off."],
                 ["1.11 Clean-up", "No program left behind", verdict("PASS"), "The process ends after a minute without motion, and with AnyCam."],
                 ["6.1 Security", "Untrusted input", verdict("PASS"), "Programs are started with argument lists; no shell."],
                 ["6.2 Dependencies", "Least external software", verdict("PASS"), "No new package."],
                 ["Rule 9 (privacy)", "Whole change", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No new overlay; the REC button's text can be longer."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_labels.py", "Rewritten: the motion event, where to look, what counts, turns between cameras, names."],
                 ["anycam_label_worker.py", "Takes a keyframe and its views instead of a file."],
                 ["anycam_motion.py", "Tells the AI when motion starts; hands it the newest whole keyframe."],
                 ["camera_discovery.py, config.yaml, run.sh, translations", "The new setting; the waiting line of files is gone."],
                 ["page_script.py, ha_integration/", "The label next to REC; the object_detected event (integration 1.0.4)."],
                 ["tests/", "The recognition tests rewritten."]],
                W_FILES)]
    s += [h1("Not done or not tested")]
    s += bullets(["Accuracy on real recordings: CrystalHeeler chose a live test instead.",
                  "Speed, heat and memory of the live way on a Raspberry Pi.",
                  "Recognition needs the recording stream; a recording made while that is down gets no name for what it shows."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
