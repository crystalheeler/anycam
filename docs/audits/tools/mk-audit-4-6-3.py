"""Audit report for AnyCam 4.6.3 - the add-on's own icon and logo.

    python docs/audits/tools/mk-audit-4-6-3.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.6.3 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - branding - tag 4.6.3" % DATE, S_SUB),
         p("The add-on store showed Home Assistant's default puzzle piece for AnyCam because the add-on had no "
           "icon.png or logo.png. CrystalHeeler chose a new design on 14 December 2026: a box camera on a "
           "tripod as the icon, and the AnyCam name spelled with camera shapes as the logo, in the same "
           "cyan-to-purple-to-pink colors as CrysLog. No code that runs in the add-on changed.")]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["icon.png (new)", "128 x 128, transparent corners. Shown on the add-on store card."],
                 ["logo.png (new)", "250 x 100, transparent. Shown on the add-on's info page."],
                 ["package_release.py", "The zip carries icon.png and logo.png at the top of anycam/, where the "
                  "Supervisor looks for them. The CRLF check skips .png files, whose signature always holds "
                  "CR LF."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md", "4.6.3 and its changelog entry."]],
                [2.2 * inch, 4.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "942 of 942."],
                 ["JavaScript page checks", verdict("PASS"), "268 of 268."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Package", verdict("PASS"), "64 entries, no backslashes, no CRLF in text files; both images "
                  "present."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6", "Dependencies", verdict("PASS"), "No new software; the images are plain PNG files "
                  "drawn for AnyCam."],
                 ["Part 1.18", "Tests", verdict("PASS"), "No behaviour changed; the full suite still passes."],
                 ["Rule 9 (privacy)", "New text and images", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No page change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["icon.png, logo.png (new)", "The add-on's icon and logo."],
                 ["package_release.py", "Images in the zip; CRLF check skips images."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md", "4.6.3."]],
                W_FILES)]
    s += [h1("Not changed")]
    s += bullets(["The add-on's own page (the camera grid) has no logo; that is a separate change if wanted.",
                   "The Home Assistant integration's brand icon on the Integrations page."])
    return s


if __name__ == "__main__":
    path = build("4.6.3", story(), "anycam-4.6.3-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
