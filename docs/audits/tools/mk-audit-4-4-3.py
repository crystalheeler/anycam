"""Audit report for AnyCam 4.4.3 — B106, B107.

    python docs/audits/tools/mk-audit-4-4-3.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.3 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B106, B107 - tag 4.4.3" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-09: the Scans menu on a phone (B106), and a removed card "
           "given back only when its port is open (B107). CrystalHeeler reported both from test system A: a phone "
           "screenshot of the Scans menu, and the old Oak-D add-on card that came back after a rescan while the "
           "add-on was stopped.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B106", "anycam_page.py: below 600 px wide, the host list is a two-column grid (checkbox; address "
                  "with the host name under it), the two port-scan buttons share the width, and the network rescan "
                  "has its own row under a line; its button wraps under the Deeper Scan box with large text. The "
                  "address keeps one line (nowrap), the name wraps (overflow-wrap anywhere). The dash before a host "
                  "name moved from the text (page_script.py) to a ::before rule, so the phone layout can drop it. "
                  "The address box's example is shorter."],
                 ["B107", "anycam_scan.py: _scan_restore_removed takes the open ports nmap found on the host "
                  "(_open_port_set) and gives back only the removed cards whose port is among them "
                  "(_removed_port_open). Cause: since 3.7.5-rc2.0 (B53) any live host got its removed cards back. "
                  "The host running AnyCam is always live, so a stopped add-on's card returned on every rescan. "
                  "The check uses the scan's own port list, so fragile cameras get no extra traffic. An ONVIF "
                  "multicast answer, and a card with no port (an appliance card), keep the old rule. A card not "
                  "given back leaves the host to the normal probe of its open ports."]],
                [1.0 * inch, 5.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "943 of 943. New: FF1 to FF4 (the phone layout rules and the "
                  "example text), FF5 to FF8 (closed port: no card; open port: card; ONVIF answer and no-port card: "
                  "card; the open-port set). AO4 now also checks that both host loops pass the open ports."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244."],
                 ["Card behaviour", verdict("PASS"), "5 of 5."],
                 ["Home Assistant (F12)", verdict("PASS"), "13 of 13 on Home Assistant 2026.10.4."],
                 ["Layout (B106)", verdict("PASS"), "The built page with five sample hosts, in a browser at 360x800 "
                  "(normal text and text at 130%), 812x375 and 1366x768. No sideways scroll at any size."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>B106 in Home Assistant's phone app.</b> The check used a browser at phone sizes; the 130% "
                    "text size is an estimate of the reported phone.",
                    "<b>B107 in a real rescan.</b> The test system A rescan with the Oak-D add-on stopped is for "
                    "CrystalHeeler after the update: remove the card once more, then rescan."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1", "Function design, exceptions", verdict("PASS"), "Two small pure helpers; a bad port "
                  "value is skipped, not raised."],
                 ["Part 4", "CSS", verdict("PASS"), "One media query; no fixed heights; f-string braces doubled."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-09."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "Sample addresses in 10.0.0.x and 192.168.50.x."],
                 ["Rule 10", "Fits every screen", verdict("PASS"), "Checked at 360x800, 812x375 and 1366x768."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_page.py, page_script.py", "B106."],
                 ["anycam_scan.py", "B107."],
                 ["tests/test_server.py", "FF1 to FF8; AO4."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.4.3; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.3", story(), "anycam-4.4.3-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
