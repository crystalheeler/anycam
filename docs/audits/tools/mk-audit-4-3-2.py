"""Audit report for AnyCam 4.3.2 — B101, B91.

    python docs/audits/tools/mk-audit-4-3-2.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.3.2 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B101, B91 - tag 4.3.2" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-06: 4.3.2 = B101 and B91, then 4.4.0 = D10, D11, F12 "
           "and B59. B101 was found in the code while designing D10 and confirmed on a Pi by CrystalHeeler: "
           "AnyCam's page opened from another computer on the network with no Home Assistant login.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B101", "The add-on runs on the host network (host_network: true) and its web server listens on "
                  "0.0.0.0:8099. A middleware (_ingress_only, camera_discovery.py) now passes only Home Assistant's "
                  "ingress proxy, 172.30.32.2, and loopback (anycam_net.is_allowed_client; IPv4-mapped IPv6 "
                  "included). All others get 403. A refused address is logged once an hour. AnyCam has no callers "
                  "of its own web server (checked: no request to its own port in the code), so nothing inside "
                  "AnyCam is refused."],
                 ["B91", "The recording stream's retry wait doubles from 10 s but is capped at 60 s "
                  "(MOTION_BUF_RETRY_MAX_S), not 300 s. While it waits, it tries again after 10 s once live "
                  "detection on the same camera is back (_buffer_retry_wait, anycam_motion.py). The detection "
                  "stream keeps its 5-minute cap (B20: a stream that answers 404 for hours)."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "914 of 914. New: CC1 (allowed and refused addresses), "
                  "CC2 (403 for a network caller; ingress and loopback served), CC3 (one log line an hour for "
                  "each address), CC4 (the check is on the app), CC5 (1-minute cap), CC6 (early retry once "
                  "detection is live; the full wait without it)."],
                 ["JavaScript behaviour", verdict("PASS"), "241 of 241; no page change."],
                 ["Field", verdict("NOTED"), "Not run."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>B101 on a Pi.</b> The ingress address 172.30.32.2 is Home Assistant's documented proxy "
                    "address; the add-on page through Home Assistant was not opened on a Pi with this build. "
                    "If it shows 403, the log line names the address the proxy used.",
                    "<b>B91 after a real DVR outage.</b> Tested with the wait function alone."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"),
                  "The check reads the request's peer address only; the wait sleeps with asyncio."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"), "ValueError for an unreadable address."],
                 ["Part 6 security", "Validate at the boundary; allowlist", verdict("PASS"),
                  "An allowlist of two sources, applied to every route, before any handler runs."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-06."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"),
                  "No names or addresses of the test networks; tests use made-up ones."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_net.py", "B101 is_allowed_client, INGRESS_PROXY."],
                 ["camera_discovery.py", "B101 _ingress_only middleware on make_app; version."],
                 ["anycam_motion.py", "B91 MOTION_BUF_RETRY_MAX_S, _buffer_retry_wait."],
                 ["tests/test_server.py", "CC1-CC6."],
                 ["config.yaml, CHANGELOG.md, docs", "4.3.2; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.3.2", story(), "anycam-4.3.2-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
