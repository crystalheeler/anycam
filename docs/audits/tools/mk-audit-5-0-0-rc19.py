"""Audit report for AnyCam 5.0.0-rc19 - a public trained model, Ignore in the live view, known cameras.

    python docs/audits/tools/mk-audit-5-0-0-rc19.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc19"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 2 January 2027: 5.0.0-rc18 plus the public trained NanoDet, room for the second "
           "private models, the fixes for cameras that are not found, Restore settings for known cameras, and Ignore in "
           "Enhanced View.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["NanoDet-trained-public", "A new entry in the AI's model menu, downloaded when chosen (about 2 MB). Person starts at 55%, Vehicle at 50%."],
                 ["Second private models", "NanoDet-trained-custom-2 and LibreYOLO-trained-custom-2, shown only where their files "
                  "are. The first versions stay. Person and Vehicle start at 50% and 65%."],
                 ["Confidence", "Sets that exist stay as they are. Only the new models get start values."],
                 ["Ignore in Enhanced View", "A click on a live box holds that moment and opens the player's panel: Ignore, Cancel, "
                  "Undo. Same list, same matching (40% overlap, 30 for each camera). Not on cameras that turn. An ignored box "
                  "leaves the live view at once."],
                 ["Known cameras", "A scan that finds a known camera at a new address asks: Restore settings or Start fresh. "
                  "Nothing changes before the answer. One phone notification for each device."],
                 ["Cameras not found", "No \"stuck\" bar on them. \"Not found after upgrade\" goes when video arrives. The lost-video "
                  "notification also comes for a camera that was off when AnyCam started."],
                 ["Unchanged", "Tracking, movement, zones, recording, naming and all settings. The model in use stays chosen."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("The public model"), p("Trained from the published NanoDet on 40,822 public pictures. Contains no private footage. Test on new pictures, "
           "with Person and Animal at 55% and Vehicle at 50%. Each cell: found / false names."),
          table([["Pictures", "Object", "NanoDet 320", "NanoDet-trained-public"],
                 ["2,146 from new public places", "Person, of 477", "180 / 1", "232 / 10"],
                 ["", "Vehicle, of 668", "251 / 16", "382 / 17"],
                 ["", "Animal, of 1,125", "25 / 2", "131 / 6"],
                 ["377 stills of the private test", "Person, of 351", "38 / 1", "48 / 1"],
                 ["", "Vehicle, of 564", "123 / 0", "158 / 3"]],
                [2.3 * inch, 1.5 * inch, 1.2 * inch, 1.6 * inch]),
          p("AnyCam's own model process, with the finished download, found 48 people at 55% and 160 vehicles at 50% on the 377 stills: the same as the training test but for 2 more vehicles. Trained models made from private recordings still find far more on that private test.")]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1279 of 1279 on the PC."],
                 ["JavaScript page checks", ok, "380 of 380; card 5 of 5."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6, security", "Downloads", ok, "The new model comes from a fixed address and is checked by SHA-256."],
                 ["Dependencies", "Least external software", ok, "No new program."],
                 ["Settings", "Kept over the update", ok, "Tested with the confidence sets of 5.0.0-rc18."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names, addresses or private models."],
                 ["Rule 10", "Overlay fit", ok, "Checked at 375x812, 812x375 and 1366x768."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ai_setup.py", "The public model and the second private ones, with their start values."],
                 ["anycam_known.py (new), anycam_scan.py, camera_discovery.py", "Known cameras at a new address."],
                 ["anycam_feed.py", "The bar, the message and the notification for cameras that are not found."],
                 ["anycam_ai.py, page_script.py, anycam_page.py", "Ignore in Enhanced View and the message for known cameras."],
                 ["www/ai-LICENSES.txt, CHANGELOG.md, verify_release.py, tests", "The licences, the text and the checks."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["Ignore in Enhanced View and Restore settings on a Raspberry Pi with real cameras. Both ran in the real program "
                  "in the cloud, with looped or simulated video.",
                  "The public model on live video."])
    s += [h1("Known limits")]
    s += bullets(["A new address is noticed only at a scan.",
                  "Live boxes show only while something moves, and can trail behind something fast.",
                  "Cameras whose boxes come only after the recording is checked (4K only) have no boxes in the live view."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
