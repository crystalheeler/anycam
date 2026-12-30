"""Audit report for AnyCam 5.0.0-rc10 - real movement, the player with boxes (C51).

    python docs/audits/tools/mk-audit-5-0-0-rc10.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc10"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - C51 - before publishing" % DATE, S_SUB),
         p("Objects count as moving only when the picture really changed where they are, and the Storage tab has a "
           "player that shows the AI's boxes. CrystalHeeler ordered the build, publishing and the installation on "
           "test system A on 30 December 2026, without replaying old recordings first.")]
    s += [h1("Why"),
          p("All 261 recordings of the first seven hours of 5.0.0-rc9 on test system A were reviewed. Wrong labels: "
            "person in 9 of 10 files, animal in 8 of 9, vehicle in 28 of 61. The boxes around parked cars, a sign and "
            "stones wobbled, which counted as movement, and people and animals found by a once-a-second look "
            "counted as moving at once. 107 of 114 starts by those looks came from finds below the confidence settings.")]
    s += [h1("What works differently"),
          table([["Part", "Behaviour"],
                 ["Moving", "The box must have moved and the picture must have changed inside it: at least 15% of the box, "
                  "and at least 3 cells of a 320 x 160 picture, by more than 14 of 255 brightness steps, against pictures "
                  "of the last 10 seconds. A change of the whole picture's brightness is taken out. For live video, "
                  "the once-a-second looks and recordings checked afterward."],
                 ["People and animals where motion was seen", "Still count at once, if the picture changed there. After a "
                  "once-a-second look they must move first."],
                 ["Once-a-second looks", "Use the confidence settings. Weaker finds are left out."],
                 ["Player", "A Play button for each recording, raw detections too. Boxes on/off, previous, next. Orange: "
                  "counted. Dashed: seen, standing still."],
                 ["Box file", "One beside each recording, same name, ending .boxes.json. Renamed, moved, uploaded and "
                  "deleted with it, also by Overwrite. One left alone is removed about every 10 minutes. Live finds "
                  "are placed 0.7 seconds earlier: measured delay on three cameras of test system A, 0.5 to 0.75."],
                 ["Alerts", "A Watch recording button. Before the recording has ended, the player says so and waits."],
                 ["Installing", "GitHub builds the add-on once for Raspberry Pi and PC, and Home Assistant downloads it. "
                  "Before, each system built it, about 18 minutes on a Raspberry Pi 4. The store gets a version only "
                  "when its image can be downloaded without a login."],
                 ["Storage tab on a phone", "Name, size and buttons. The name had no room before."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "8 of 8, on the PC."],
                 ["Python integration", verdict("PASS"), "1099 of 1099 on the PC (1101 on Linux)."],
                 ["JavaScript page checks", verdict("PASS"), "334 of 334."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "Part of gate 8, which fails when they fail or cannot run."],
                 ["Browser", verdict("PASS"), "Chromium at 1366 x 768, 375 x 812 and 812 x 375: the player and the "
                  "Storage tab."],
                 ["Complete run", verdict("PASS"), "Two known recordings as live streams through detector, recorder and "
                  "AI on a cloud computer: a person and a vehicle were named and got box files; an animal was missed."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop never blocked", verdict("PASS"), "Files are judged and the folders "
                  "swept in threads. The live comparison works on one small grey picture."],
                 ["Part 2, errors", "No lost recording", verdict("PASS"), "A box file that cannot be written or moved "
                  "changes nothing for its recording."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "Two new endpoints, read only, behind the same "
                  "checks as the Storage tab's; paths outside the recording folders are refused."],
                 ["Dependencies", "Least external software", verdict("PASS"), "Nothing new in the add-on. The image is built by GitHub Actions with GitHub's own checkout step only."],
                 ["Settings", "Kept over the update", verdict("PASS"), "No setting is new or changed."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "The player fits all three screens. It is listed in the "
                  "gate as full screen by design; its size was checked in the browser."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_boxes.py (new)", "The box files."],
                 ["anycam_tracker.py, anycam_ai.py", "Real movement, confidence in the looks, what the player draws."],
                 ["anycam_storage.py, anycam_disk.py, anycam_upload.py", "Box files go with their recordings."],
                 ["anycam_ai_alerts.py, anycam_motion.py, anycam_zones.py", "Watch recording."],
                 ["anycam_page.py, page_script.py", "The player, the Storage tab on a phone."],
                 ["camera_discovery.py, anycam_modules.py, Dockerfile", "The new module and endpoints."],
                 ["config.yaml, .github/workflows/image.yml (new), docs/tools/wait-image.py (new)", "The finished image."],
                 ["CLAUDE.md, verify_release.py", "More than one digit is allowed in the rc number; the player in rule 10; "
                  "the gate wants the image line."],
                 ["tests", "Checks LA24 to LA27, PL1 to PL3."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["The effect of the new movement rule on the known recordings and on the wrong labels of 5.0.0-rc9. "
                  "It can also miss real people or animals that hardly change the picture.",
                  "This version on a Raspberry Pi before publishing: its load and heat.",
                  "The player in Home Assistant's phone app, and 4K recordings in browsers without H.265.",
                  "The Watch recording button on a real phone, and box files on a real upload server."])
    s += bullets(["Headlights, shadows and branches moving across something still change the picture there: some wrong "
                  "labels remain."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
