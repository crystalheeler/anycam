"""Audit report for AnyCam 5.0.0-rc16 - cameras that turn, connection light, stuck streams.

    python docs/audits/tools/mk-audit-5-0-0-rc16.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc16"


def story():
    ok = verdict("PASS")
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Beta audit - %s - before publishing" % DATE, S_SUB),
         p("Ordered by CrystalHeeler on 30 December 2026: 5.0.0-rc15 plus motion detection for cameras that turn, a light for the "
           "full connection to each camera, a strip for a stream that is stuck, and a fix for a camera whose sound never arrives.")]
    s += [h1("What is different"),
          table([["Part", "Behaviour"],
                 ["This camera turns (PTZ)", "A switch per camera, off by default. The camera is asked 3 times a second whether it moves, and "
                  "its picture is watched. Detection pauses during a turn and starts again 1 s after it. A recording of something recognized "
                  "goes on through it for up to 60 s. New names wait 0.5 s. Zones and Ignored rest."],
                 ["Connection light", "The full connection from the viewer's device to the camera, in two parts that are added up: the device to "
                  "AnyCam (the page sends a number over a WebSocket and gets it back) and AnyCam to the camera (a ping), each every 2 s, by the "
                  "median of 10 s. Green under 50 ms with nothing lost; yellow from 50 ms or with one lost answer on either part; red over 500 ms "
                  "or 5 s of silence on either part. A camera that ignores pings: a timed connection every 30 s."],
                 ["Where it is", "The dot beside the name on the card; no longer on the picture. In Enhanced View as before, with "
                  "'Connection stability' to its left."],
                 ["Strip on the card", "After 60 s in which a stream did not start again: which one, since when, and on a tap why and what it "
                  "affects. Also for missing sound, only on a camera that has had real sound before (10 sound frames over 107 bytes in a row; silence has 11 to 30)."],
                 ["Sound that never arrives", "After 30 s without data the recording stream goes on without sound, straight from the camera. "
                  "AnyCam looks for the sound every 10 minutes."],
                 ["Changed on purpose", "Video never colours the light any more: no video, gaps and reconnects are the strip's matter. "
                  "The connection of the watching device now counts."],
                 ["Unchanged", "The feed lost alert. Detection on every camera without the switch."]],
                [1.6 * inch, 5.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", ok, "8 of 8, on the PC, with the Home Assistant integration tests."],
                 ["Python integration", ok, "1217 of 1217 on the PC. New: the light and the strip (LK1 to LK11, KA1 and KA2), the sound (NS), cameras that turn "
                  "(PT1 to PT17)."],
                 ["JavaScript page checks", ok, "350 of 350; card 5 of 5."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Event loop not held up", ok, "One socket for all pings; the kernel notes when an answer came. Open pages are let go when AnyCam stops."],
                 ["Part 6, security", "Logins", ok, "The password is never sent: only digests. A refused login is not tried again."],
                 ["Dependencies", "Least external software", ok, "Nothing new."],
                 ["Settings", "Kept over the update", ok, "New: the switch, in motion.json and in copies of the settings."],
                 ["Rule 9 (privacy)", "Whole release", ok, "No names or addresses."],
                 ["Rule 10", "Overlay fit", ok, "Enhanced View's label is 203 px wide with the light; it fits 375 px."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_ptz.py", "New: cameras that turn."],
                 ["anycam_link.py", "New: the ping, and the answer to the page."],
                 ["anycam_feed.py", "The strip."],
                 ["anycam_motion.py, anycam_ai.py", "The sound fix; the pause during a turn."],
                 ["anycam_zones.py, anycam_ignore.py", "They rest on a camera that turns."],
                 ["page_script.py, anycam_page.py", "The dot, the strip, the label, the switch."],
                 ["camera_discovery.py, config.yaml, Dockerfile, anycam_modules.py, CLAUDE.md", "The version and the new files."],
                 ["tests, CHANGELOG.md", "The checks above and the text."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["A real turn, at night too, and the real camera's answers with its login. Turns were imitated on 8 fixed daytime clips: "
                  "30 of 32 were seen, with no pause while nothing turned.",
                  "The load on a Raspberry Pi, and this version on one before publishing.",
                  "The sound fix against a real recorder; it was tried with a made-up camera."])
    s += [h1("Known limits")]
    s += bullets(["Nothing is detected during a turn or for 1 to 1.5 s after it.",
                  "A sudden change of light, or something that fills half the picture, can pause detection on a camera with the switch on.",
                  "A camera with few connections (the Hipcam family) is not asked; only its picture is watched."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
