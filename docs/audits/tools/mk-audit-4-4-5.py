"""Audit report for AnyCam 4.4.5 - B108, slow WiFi cameras missed by the scan.

    python docs/audits/tools/mk-audit-4-4-5.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.5 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B108 - tag 4.4.5" % DATE, S_SUB),
         p("Scope and version confirmed by CrystalHeeler on 2026-12-10. After a fresh install of 4.4.4 on test "
           "system B, the scan made no card for the two ESP32 camera boards. The log said \"No camera port open\" "
           "for both, while their RTSP and HTTP ports were open.")]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["B108", "anycam_scan.py: focused_nmap_scan and broad_nmap_scan pass -Pn. Cause: both ran nmap's "
                  "own host discovery again at -T4 on hosts the sweep had already found alive. The ESP32 boards "
                  "answer in 150-250 ms on WiFi and failed it, so their ports were never scanned. Reproduced with "
                  "the same command: one board missed 3 times of 3; with -Pn both boards were found every time. "
                  "The sweep (-sn) still decides which hosts are alive, so no dead address is port-scanned."]],
                [1.0 * inch, 5.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "946 of 946. New: GG1 and GG2 (both port scans pass -Pn), "
                  "GG3 (the sweep keeps its -sn discovery)."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244."],
                 ["Card behaviour", verdict("PASS"), "5 of 5."],
                 ["Command on the network", verdict("PASS"), "The focused scan command against the two boards "
                  "from a PC on test system B, with and without -Pn, three runs each."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>A full rescan on the Pi</b> is checked after the update on test system B."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1", "Change size", verdict("PASS"), "One argument in two commands, with a comment."],
                 ["Part 6", "Security", verdict("PASS"), "No new input reaches the command; host list unchanged."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-10."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "Sample addresses in 10.0.0.x."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_scan.py", "B108."],
                 ["tests/test_server.py", "GG1 to GG3."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.4.5; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.5", story(), "anycam-4.4.5-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
