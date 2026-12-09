"""Audit report for AnyCam 4.4.4 - the integration removes itself after AnyCam is uninstalled.

    python docs/audits/tools/mk-audit-4-4-4.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.4.4 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - uninstall cleanup - integration 1.0.2 - tag 4.4.4" % DATE, S_SUB),
         p("Scope ordered by CrystalHeeler on 2026-12-09: since 4.4.0 the known issues said \"The integration "
           "stays after AnyCam is removed. Delete custom_components/anycam to remove it.\" Home Assistant gives "
           "an add-on no uninstall hook, so the integration now checks for itself and offers the removal as a "
           "Repairs fix. The add-on itself is unchanged apart from the version.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["Check", "ha_integration/anycam/cleanup.py: addon_installed() lists the add-ons through the "
                  "Supervisor client. Installed means any slug equal to camera_discovery or ending in "
                  "_camera_discovery (store and local copies). No Supervisor, an error or no answer gives None, "
                  "never \"removed\". Asked at setup when AnyCam does not answer, and every 5 minutes while the "
                  "WebSocket is down; never while AnyCam is connected."],
                 ["Issue", "A fixable WARNING issue addon_removed, created only when the Supervisor answers and "
                  "no AnyCam add-on is listed. Cleared when AnyCam answers again or is listed again."],
                 ["Fix", "repairs.py: one confirm step. It asks the Supervisor again (abort addon_back if AnyCam "
                  "is back), removes every anycam config entry (devices and entities go with them), deletes "
                  "custom_components/anycam and an unfinished .anycam-new copy, and posts a notification to "
                  "restart Home Assistant. The delete refuses any folder that is not custom_components/anycam."],
                 ["Setup", "__init__.py: an unanswered setup with AnyCam gone retries with the message \"AnyCam is "
                  "not installed; see Settings > Repairs\"; the watch starts after a good setup."],
                 ["Version", "Integration 1.0.1 to 1.0.2, so the add-on copies it and asks for one restart."]],
                [1.0 * inch, 5.6 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "943 of 943."],
                 ["JavaScript behaviour", verdict("PASS"), "244 of 244."],
                 ["Card behaviour", verdict("PASS"), "5 of 5."],
                 ["Home Assistant (F12)", verdict("PASS"), "22 of 22 on Home Assistant 2026.10.4 and 22 of 22 on "
                  "2026.2.3. New: the issue when AnyCam is gone; none when stopped or unknown; cleared on "
                  "connect; the 5-minute watch; the Supervisor list rules; the fix through Home Assistant's "
                  "Repairs API removes entries and files and nothing else; the fix stops when AnyCam is back; "
                  "the delete refuses another folder."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>A real uninstall on Home Assistant OS.</b> The Supervisor was a stand-in in the tests. "
                    "The field check is for CrystalHeeler: uninstall AnyCam on a test system, wait 5 minutes, "
                    "run the fix in Settings > Repairs, restart, then reinstall AnyCam.",
                    "<b>Dashboard cards</b> that show AnyCam cameras are not removed; the fix's text says so."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1", "Exceptions", verdict("PASS"), "One broad except, commented: any Supervisor failure "
                  "means \"cannot tell\", so nothing is removed."],
                 ["Part 1", "Blocking I/O in async", verdict("PASS"), "The folder delete runs in the executor."],
                 ["Part 6", "Destructive action", verdict("PASS"), "Only on the user's press, re-checked first, "
                  "limited to custom_components/anycam."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-09."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names, addresses or slugs of the test "
                  "systems; the sample store slug is made up."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["ha_integration/anycam/cleanup.py, repairs.py", "New: the check, the issue, the fix."],
                 ["ha_integration/anycam/__init__.py", "The check at setup; the watch."],
                 ["ha_integration/anycam/strings.json, translations/en.json", "The issue and fix text."],
                 ["ha_integration/anycam/manifest.json, const.py", "Integration 1.0.2."],
                 ["tests/ha/test_anycam_integration.py", "Nine new tests (ten runs)."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.4.4; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.4.4", story(), "anycam-4.4.4-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
