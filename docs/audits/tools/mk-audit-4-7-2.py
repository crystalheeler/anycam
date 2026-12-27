"""Audit report for AnyCam 4.7.2 - Enhanced View returns to live video by itself (B117).

    python docs/audits/tools/mk-audit-4-7-2.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "4.7.2"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - B117 - tag %s" % (DATE, VERSION), S_SUB),
         p("After a go2rtc restart, Enhanced View said the camera did not answer, showed snapshots, and stayed "
           "on them until it was closed and opened again. CrystalHeeler approved on 27 December 2026 that it "
           "keeps trying and returns to live video by itself.")]
    s += [h1("Causes and fixes"),
          table([["Cause in 4.7.1", "4.7.2"],
                 ["One failed start ended live video for that visit.",
                  "A new player starts behind the snapshots after 5, 10, 20 and 30 s, then every 60 s, and takes "
                  "their place at its first picture. Closing Enhanced View ends it. A hidden page and an open "
                  "zone window wait."],
                 ["Once video had played, nothing ended a player that got no more pictures.",
                  "20 s with no new picture: snapshots and new tries."],
                 ["When every play mode reported an error, it was remembered as a codec error until the page was "
                  "reloaded, also when the camera was only away. Cards did the same.",
                  "Only a codec mismatch is remembered."],
                 ["With two streams and the camera away, High and Low replaced each other several times a second.",
                  "One way back, then snapshots."],
                 ["A switch back to a level that was not available left a player without a time limit.",
                  "It ends in snapshots and new tries."]],
                [3.0 * inch, 3.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "990 of 990; AK7 extended for the new log lines."],
                 ["JavaScript page checks", verdict("PASS"), "293 of 293; 19 new for B117. One older check now "
                  "feeds moving pictures, because a still counter is a lost feed since this release."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22, in Home Assistant 2026.10.4."],
                 ["go2rtc killed as Enhanced View opens", verdict("PASS"), "Chrome 159, go2rtc 1.11.0, an H.264 test "
                  "camera with two streams. 4.7.1: still on snapshots after 90 s. 4.7.2: live again in 6 s."],
                 ["go2rtc killed while playing", verdict("PASS"), "Live again in about 15 s from the first kill."],
                 ["Camera frozen for 30 s while playing", verdict("PASS"), "Snapshots after 20 s; live again about "
                  "8 s after the camera came back."]],
                [1.7 * inch, 0.7 * inch, 4.2 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1, async", "No blocking calls", verdict("PASS"), "Three answers gained a retry field; "
                  "no new I/O."],
                 ["Part 2, async hygiene", "Stale work after await", verdict("PASS"), "Each try checks its session "
                  "after every await; one timer, cleared on close."],
                 ["Part 2, errors", "No unhandled rejection", verdict("PASS"), "Requests are caught; a failed one "
                  "counts as a failed try."],
                 ["Part 4", "Styles", verdict("PASS"), "Inline position and opacity, reset when live video shows."],
                 ["Dependencies", "Least external software", verdict("PASS"), "None added."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "The longest message and the info bar at 375x812, "
                  "812x375 and 1366x768: inside the screen."],
                 ["Logging", "Verbose", verdict("PASS"), "Every try and its outcome is logged."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["page_script.py", "The tries, the 20 s check, codec errors only, the level switch."],
                 ["anycam_focus.py", "Says when a later try can work."],
                 ["anycam_go2rtc.py", "Log lines."],
                 ["tests/test_page.mjs, tests/test_server.py", "New checks."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["Not yet run on the test systems' own cameras, or in Firefox, Safari or the phone app.",
                  "H.265 and MJPEG cameras use the same code but were not in the browser test."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
