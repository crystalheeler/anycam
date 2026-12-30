"""Audit report for AnyCam 5.0.0-rc9 - looks, confidence, alerts, camera settings (C48, C49, C50).

    python docs/audits/tools/mk-audit-5-0-0-rc9.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc9"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - C48, C49, C50 - before publishing" % DATE, S_SUB),
         p("The AI looks at every camera about once a second while nothing moves, each object type has its own "
           "confidence and can send alerts, and the camera settings window is new. CrystalHeeler ordered the build "
           "and its installation on test system A on 30 December 2026.")]
    s += [h1("What works differently"),
          table([["Part", "Behaviour"],
                 ["Once-a-second looks", "Only while no camera is triggered. Whole picture, no close-up. An object that "
                  "is recorded and moved by a quarter of its own size since an earlier look (at least 1.2% of the "
                  "picture) starts the AI. One that seems to have leapt far must be found a third time. What "
                  "appears or stays where it is starts nothing."],
                 ["AI time", "Triggered cameras first, in even turns; motion on a 4K-only camera also stops the looks; then the looks; then recorded files."],
                 ["Cameras with only a 4K stream", "A look at each new snapshot. A find starts a recording, and the AI "
                  "checks the file: one frame a second, the whole file decoded. A type counts when found in 2 frames, or in one at 60% or more, never below its confidence."],
                 ["Confidence", "One slider for each type, 20% to 90%, for live video, looks and files. At first person 35, "
                  "animal 20, vehicle 35, the others 50. Finding it several times and movement are still needed."],
                 ["Small-movement check", "Has a switch, on at first. A zone's own sensitivity counts inside it. A place "
                  "where nothing was found is ignored for 20 seconds, doubling to 10 minutes; it does not grow."],
                 ["Raw detections", "Everything that started the AI and was turned down, whatever started it."],
                 ["Files", "Up to twice the file length. A find in one file of an event keeps all of them."],
                 ["Alerts", "For recorded types only, off at first. Once per event; a second type changes the same "
                  "notification without a sound. A phone switch, on at first. Late finds name the time."],
                 ["Missing AI files", "A notice with a button. Nothing is downloaded without a yes."],
                 ["Camera settings window", "Redesigned. A changed Alert After replaces the cameras' times, but not Off."]],
                [1.4 * inch, 5.2 * inch])]
    s += [h1("Tried on known recordings"),
          p("46 recordings of test system A, picked because earlier tests missed or mistook many of them. Played in "
            "real time as 960 x 480 streams through the complete detector, recorder and AI, three at once, at "
            "sensitivity 100, on a cloud computer. This is not the Raspberry Pi."),
          table([["Version", "People", "Moving vehicles", "Animals", "False labels", "Raw files"],
                 ["5.0.0-rc9, starting values", "12 of 13", "18 of 26", "3 of 13", "15", "14"],
                 ["5.0.0-rc8, fixed 48%", "12 of 13", "14 of 26", "0 of 13", "2", "10"]], [2.0 * inch, 0.9 * inch, 1.1 * inch, 0.8 * inch, 0.9 * inch, 0.8 * inch]),
          p("The lower confidence finds more and is wrong more often. The insect at the lens (a bee) was called a person and a vehicle, 36% each, and recorded. At 40% and 48% it was turned down. This run was made before the last two corrections (a 4K-only camera's motion stops the looks; one find of 60% is enough in a file), which do not concern these streams."),
          p("The once-a-second looks alone, on one frame a second of the same recordings: they noticed the event in 9 of 13 with "
            "people, 15 of 26 with vehicles and 5 of 13 with animals, and started once for nothing in 5 "
            "recordings without any. Parked cars started nothing in those five.")]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "8 of 8, on the PC."],
                 ["Python integration", verdict("PASS"), "1082 of 1082 on the PC (1084 on Linux)."],
                 ["JavaScript page checks", verdict("PASS"), "330 of 330."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 with Home Assistant 2026.10.4."],
                 ["Browser", verdict("PASS"), "Chrome at 1366 x 768, 375 x 812 and 812 x 375: the AI window and the "
                  "camera settings window."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", verdict("PASS"), "Snapshots are decoded in a thread, "
                  "files at the lowest priority; alerts are sent in their own tasks."],
                 ["Part 2, errors", "No lost recording", verdict("PASS"), "Too busy to judge, a dead process and an "
                  "unreadable file keep the recording."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "No new endpoint. Alerts carry the camera's name "
                  "and the type, no picture, and go only through Home Assistant."],
                 ["Dependencies", "Least external software", verdict("PASS"), "Nothing new."],
                 ["Settings", "Kept over the update", verdict("PASS"), "Settings of 5.0.0-rc8 stay; new ones get their first values."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "Both windows fit all three screens and scroll inside."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ai.py, anycam_tracker.py", "Looks, sharing, confidence, raw detections, files, notice."],
                 ["anycam_ai_alerts.py (new)", "Alerts by object type."],
                 ["anycam_ai_setup.py", "The new settings; no download without a yes."],
                 ["anycam_motion.py", "Double file length, snapshots for the looks, the marks on the sliders."],
                 ["anycam_feed.py", "Alert After replaces the cameras' times, but not Off."],
                 ["anycam_page.py, page_script.py", "The AI window, the camera settings window, links from alerts."],
                 ["camera_discovery.py, anycam_modules.py, Dockerfile", "The new module."],
                 ["tests", "Checks LA18 to LA23, LB6 and C49."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["This version on a Raspberry Pi before publishing: its load and heat with the looks on six cameras, and how "
                  "long recordings of a 4K-only camera wait for the AI.",
                  "Alerts on a real phone, and their Open camera button in Home Assistant.",
                  "The jump of the Global Settings button in Home Assistant.",
                  "Carried objects, sports and electronics on real recordings."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
