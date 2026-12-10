"""Audit report for AnyCam 4.4.7 - B110, a quiet WiFi camera dropped out of a scan.

    python docs/audits/tools/mk-audit-4-4-7.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.7 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B110 - tag 4.4.7" % DATE, S_SUB),
         p("Scope chosen by CrystalHeeler on 2026-12-10 (\"Recheck quiet hosts + known IPs\") after a measured "
           "comparison of options. A rescan on test system B after 4.4.6 gave an ESP32 board no card: the log "
           "listed it under \"No camera port open\", although it answered pings and the next scan found it.")]
    s += [h1("Measurements behind the choice"),
          table([["Test (two ESP32 boards, PC on test system B)", "Result"],
                 ["Fast SYN scan, 5 to 8 runs back to back", "554 and 81 went to no-response after 3 or 4 runs; "
                  "a board sometimes missing from a run entirely. Recovered within 5 s."],
                 ["SYN scan with 500 ms minimum wait, 6 retries", "Same failures (2 of 6 runs missed 554). Longer "
                  "waits do not help: the board does not answer late, it does not answer."],
                 ["Connect scan (-sT), 6 runs back to back", "6 of 6 found 80, 81 and 554 on both boards."],
                 ["Fast pass then recheck on 10 quiet hosts", "Fast pass found nothing; the connect recheck found "
                  "the board. 26 s on Windows, where connect scans of closed ports are slow; to be measured on "
                  "the Pi."]],
                [2.6 * inch, 4.0 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["B110 recheck", "focused_nmap_scan: hosts with no open camera port get a second pass after "
                  "RECHECK_PAUSE_S (3 s) with -Pn -sT -T4 --host-timeout 30s. Hosts that answered are not rescanned."],
                 ["B110 known", "run_scan: addresses of cameras with a card or a kept removed card in the subnet are "
                  "added to the live set when no sweep heard them (_known_camera_ips)."],
                 ["B110 sweep", "discover_live_hosts: a second ARP sweep (-T3, 500 ms min RTT, 4 retries); the union "
                  "is kept."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "954 of 954. New: II1 (recheck of quiet hosts only, its "
                  "finds kept), II2 (no recheck when all answered), II3 (known and removed addresses in the subnet), "
                  "II4 (two sweeps, union). GG1 to GG3 updated for the extra call and sweep."],
                 ["JavaScript and card", verdict("PASS"), "Run by the release gate."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>Scan time on the Pi</b> with the recheck, and a remove-and-rescan of an ESP32 board, are "
                    "checked after the update on test system B, which needs CrystalHeeler's OK."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1", "Change size", verdict("PASS"), "One extra pass, one helper, one extra sweep."],
                 ["Part 6", "Security", verdict("PASS"), "Same host list and ports; connect scan opens and closes."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-10."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "Sample addresses in 10.0.0.x."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_scan.py", "B110."],
                 ["tests/test_server.py", "II1 to II4; GG1 to GG3 updated."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.4.7; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.7", story(), "anycam-4.4.7-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
