"""Audit report for AnyCam 4.4.6 - B109, a removed open camera came back locked.

    python docs/audits/tools/mk-audit-4-4-6.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.6 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B109 - tag 4.4.6" % DATE, S_SUB),
         p("Scope and version confirmed by CrystalHeeler on 2026-12-10 (\"Lock fix only\"). After removing the two "
           "ESP32 camera cards on test system B and rescanning, both came back as \"Credentials required\", "
           "although their streams need no login. Card names are left as the camera reports them; renaming stays "
           "in AnyCam.")]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["B109", "camera_discovery.py: new _had_login(cam). _remember_removed only marks a kept camera "
                  "needs_credentials when it had a non-empty saved login, a login inside any stream address, or "
                  "was not ready. Cause: B53 marked every kept camera needs_credentials, since the password is "
                  "dropped. An open camera has no password to drop, so it now stays ready. Saved logins are still "
                  "removed from the kept copy in every case."]],
                [1.0 * inch, 5.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "949 of 949. New: HH1 (open stream kept ready), HH2 (a "
                  "blank login counts as open), HH3 (a saved login or a login in the address still asks, and no "
                  "login is stored). AO3 (B53) still passes unchanged."],
                 ["JavaScript behaviour", verdict("PASS"), "Run by the release gate."],
                 ["Card behaviour", verdict("PASS"), "Run by the release gate."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>Remove and rescan on the Pi</b> is checked after the update on test system B."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1", "Change size", verdict("PASS"), "One helper and one condition, with comments."],
                 ["Part 6", "Security", verdict("PASS"), "Kept copies still hold no login; an unreadable saved "
                  "login is treated as a login."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-10."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "Sample addresses in 10.0.0.x."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["camera_discovery.py", "B109; 4.4.6."],
                 ["tests/test_server.py", "HH1 to HH3."],
                 ["config.yaml, CHANGELOG.md, docs", "4.4.6; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.6", story(), "anycam-4.4.6-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
