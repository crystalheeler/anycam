"""Audit report for AnyCam 4.5.0 - C37, automatic quality in Enhanced View; C36, the Live menu removed.

    python docs/audits/tools/mk-audit-4-5-0.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.5.0 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - C37, C36 - tag 4.5.0" % DATE, S_SUB),
         p("Scope chosen by CrystalHeeler on 2026-12-11 (\"Staged: A in 4.5.0, B in 4.6.0\"). \"Live view\" and "
           "\"classic view\" are both live, so Enhanced View now names quality instead, picks the best stream for "
           "each camera, steps down only after sustained poor video, and steps back up when it recovers. A menu "
           "still chooses by hand. The classic engine (now called Basic quality) is removed in 4.6.0 (C21).")]
    s += [h1("Options weighed before the build"),
          table([["Option", "Pi cost", "Outcome"],
                 ["A. Automatic quality between the camera's own streams", "None: go2rtc passes each stream "
                  "through", "Chosen for 4.5.0."],
                 ["B. A, plus removing the classic engine", "Saves the Pi's decode and JPEG work", "Chosen for 4.6.0, "
                  "after MJPEG passthrough is checked on the ESP32 boards."],
                 ["C. Pi-made lower levels for one-stream cameras", "Software decode of 4K H.265 on a Pi 4",
                  "Not built: the bottleneck B51 met."]],
                [2.6 * inch, 2.0 * inch, 2.0 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["Levels", "anycam_go2rtc._go2rtc_quality_levels: the camera's streams, best first, size and codec "
                  "only; api_go2rtc_focus returns them. The page names them High, Medium, Low (Full for one)."],
                 ["Judging", "Once a second: no new picture, rate under 40% of usual, 5% lost packets or a freeze "
                  "(WebRTC), a quarter of the pictures dropped, reconnecting, or an MSE jump to the live edge."],
                 ["Down / up", "10 poor seconds in 15 step down one level. 60 s with at most 2 poor step up; a level "
                  "that fails again within 10 min doubles the wait, up to 10 min."],
                 ["Switch", "A new player on the other stream; the last picture stays as the poster. A level with "
                  "no first picture goes back one level and is skipped for the visit."],
                 ["Menu", "Quality: Automatic or one level, per camera in this browser (localStorage). Replaces "
                  "the Live menu (C35); its 12-hour MSE switch and stored keys are removed."],
                 ["Wording", "Bar: the level's name, size, rate, codec, automatic or chosen. Fallback: \"Basic\", "
                  "converted by the add-on; \"Smoother stream\" for the old Quality Switch."],
                 ["Log", "LIVE-QUALITY lines for the opening level and each change, with the reason."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "958 of 958. New: AY5 (the Quality menu, no Live menu), "
                  "AY6 (levels, the log line, the stream answer)."],
                 ["JavaScript page checks", verdict("PASS"), "267 of 267. New C37: level names and filters, the "
                  "step rule (9 vs 10 poor, intermittent, skip, up after 60 s, longer wait), a High to Low switch "
                  "after 10 s with no picture, the way back from a level with no picture, a chosen level that "
                  "never moves. B89 live-mode restart check removed with the Live menu."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 on 2026.10.4."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>A real poor link</b> stepping down and back up. Checked after the update on test system B "
                    "(CrystalHeeler's standing permission for 4.5.0 and 4.6.0).",
                    "<b>The menu at 375x812 and 812x375</b> (rule 10): same label class and select as the Live menu "
                    "it replaces; checked on the live page after the update."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2", "JavaScript async", verdict("PASS"), "No await in forEach; every fetch has a catch; "
                  "a switch re-checks the session after its await."],
                 ["Part 6", "Validate at the boundary", verdict("PASS"), "The log line cuts every field to size; "
                  "levels carry no address."],
                 ["Part 1.18", "Tests first", verdict("PASS"), "Step rule and switch flow under a fake clock."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-11."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No new overlay; the menu reuses the bar's wrapping "
                  "label."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["page_script.py", "C37 block replaces C35; Enhanced View open, mount, stats, info bar, fallback "
                  "text; cards use WebRTC with MSE fallback."],
                 ["anycam_page.py", "Quality menu replaces the Live menu."],
                 ["anycam_go2rtc.py, anycam_focus.py", "Quality levels; LIVE-QUALITY log line."],
                 ["tests/test_page.mjs, tests/test_server.py", "C37, C36, AY5, AY6."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.5.0; the plan and ticket details."]],
                W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.5.0", story(), "anycam-4.5.0-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
