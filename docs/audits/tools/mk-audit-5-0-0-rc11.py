"""Audit report for AnyCam 5.0.0-rc11 - keeping up with the live video.

    python docs/audits/tools/mk-audit-5-0-0-rc11.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc11"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Two fixes, ordered by CrystalHeeler on 30 December 2026: the AI no longer falls behind the cameras, and "
           "an alert's Watch recording link works when AnyCam was not open yet. No detection rule and no setting "
           "changes.")]
    s += [h1("Why"),
          p("On test system A (Raspberry Pi 4, five recorder cameras and one other) AnyCam's main process was working "
            "83% of the time and waiting for a processor the rest. The five video readers spent about 83% of their time "
            "waiting for it. About 2 to 12 seconds of video piled up until the stream broke off and restarted, 20 to 35 "
            "times an hour per camera. Recordings could start after the object was gone, and boxes sat in the wrong place."),
          p("Most of that time went into comparing small grey pictures cell by cell in Python, four times a second "
            "for each camera.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["Picture comparison", "The same formula and limits, made once per grey level and looked up by Pillow. "
                  "Same results, 4.8 ms before and 1.0 ms now per comparison on a cloud computer."],
                 ["Frames for the AI", "The pipe holds a whole frame, so ffmpeg hands it over at once."],
                 ["Is the AI installed", "The files are still looked for every time; only their names are kept."],
                 ["Watch recording", "The link is read after the whole page script has run."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Same results", verdict("PASS"), "6,527 picture pairs, 6,027 of them from 46 recordings: changed cells, "
                  "shares, areas, brightness direction and colour are equal in every pair. Check LA19 keeps this."],
                 ["Release gate", verdict("PASS"), "8 of 8, on the PC."],
                 ["Python integration", verdict("PASS"), "1100 of 1100 on the PC (1102 of 1102 on Linux)."],
                 ["JavaScript page checks", verdict("PASS"), "335 of 335. PL4 opens a recording link before the page has "
                  "finished loading; it fails with the old code."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "Part of gate 8, which fails when they fail or cannot run."],
                 ["Complete run", verdict("PASS"), "Five known recordings at once as live streams through detector, recorder "
                  "and AI on a cloud computer. A person, two animals and a vehicle were named; one vehicle was missed and "
                  "one named that was not there. The AI is not changed."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", verdict("PASS"), "This release removes the largest "
                  "piece of work from it."],
                 ["Part 2, errors", "No lost recording", verdict("PASS"), "Where the pipe cannot be widened, it keeps its "
                  "usual size."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "Nothing new."],
                 ["Dependencies", "Least external software", verdict("PASS"), "Nothing new. Pillow was already used."],
                 ["Settings", "Kept over the update", verdict("PASS"), "No setting is new or changed."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No overlay changed."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_motion.py, anycam_objects.py, anycam_zones.py", "The faster comparison, the wider pipe."],
                 ["anycam_ai.py, anycam_ai_setup.py", "Less repeated work: zones only when something changed, file names kept."],
                 ["page_script.py", "When an alert's link is read."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md", "The version."],
                 ["verify_release.py", "The gate looks for the comparison's formula where it is now."],
                 ["tests", "Checks LA19 and PL4."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["This version on a Raspberry Pi before publishing: whether the waiting video is gone there is measured "
                  "right after the installation.",
                  "The Watch recording button on a real phone."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
