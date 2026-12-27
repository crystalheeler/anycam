"""Audit report for AnyCam 4.7.3 - live video over a VPN in 172.16.0.0/12 (B95).

    python docs/audits/tools/mk-audit-4-7-3.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "4.7.3"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - B95 - tag %s" % (DATE, VERSION), S_SUB),
         p("Away from home, over a VPN, live video on test system B never used WebRTC and came through Home "
           "Assistant instead, up to 21 seconds behind. CrystalHeeler ordered on 27 December 2026 that go2rtc "
           "offers every address a viewer can reach.")]
    s += [h1("Cause and fix"),
          table([["Cause in 4.7.2", "4.7.3"],
                 ["AnyCam gave go2rtc its home and VPN addresses. go2rtc listened on both, but takes every address "
                  "in 172.16.0.0/12 for Docker and never told the viewer about the VPN one.",
                  "Listed addresses in that range are also given as go2rtc candidates, which it sends without that "
                  "check. They are read from the running system at each start; none is written in the code."]],
                [3.3 * inch, 3.3 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "992 of 992; 2 new for B95."],
                 ["JavaScript page checks", verdict("PASS"), "293 of 293."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Viewer that reaches only the VPN address", verdict("PASS"), "Chrome, go2rtc 1.11.0, an H.264 test "
                  "source, made-up addresses. 4.7.2: address not offered, no picture. 4.7.3: first picture in "
                  "0.2 s over UDP."],
                 ["Viewer that reaches only the home address", verdict("PASS"), "Plays in both versions."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1, functions", "Small, typed, documented", verdict("PASS"), "One new helper, "
                  "is_hidden_by_go2rtc; a bad address gives False."],
                 ["Part 1, async", "No blocking calls", verdict("PASS"), "No new I/O."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "No new port or listener. Public, Docker "
                  "and Home Assistant internal addresses are still left out; no STUN server."],
                 ["Dependencies", "Least external software", verdict("PASS"), "None added."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "Made-up addresses only."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No page change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_go2rtc.py", "The candidates entry."],
                 ["anycam_net.py", "The range go2rtc hides, and the check for it."],
                 ["verify_release.py", "The contract for the new entry."],
                 ["tests/test_server.py", "Two checks."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["Not yet run on a test system when this report was made.",
                  "Safari and the phone app were not in the browser test."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
