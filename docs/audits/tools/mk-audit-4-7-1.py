"""Audit report for AnyCam 4.7.1 - the Configuration tab in sections (C44).

    python docs/audits/tools/mk-audit-4-7-1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "4.7.1"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - C44 - tag %s" % (DATE, VERSION), S_SUB),
         p("CrystalHeeler asked on 23 December 2026 for clearly divided sections on the Configuration tab "
           "(Storage first, Feed Lost Alert next, Global Recording last, Motion Calibration Log with the log "
           "settings), a push switch in place of the notify-services box, and descriptions at least half as "
           "long. He saw a preview of the whole page and approved it before anything was published.")]
    s += [h1("Design"),
          table([["Part", "How it works"],
                 ["Sections", "options and schema in config.yaml are nested one level. Home Assistant draws each "
                  "group as a panel with a title, closed at first, in schema order."],
                 ["Settings carried over", "The Supervisor keeps the old flat settings beside the new groups. "
                  "Before the first setting is read, run.sh moves each old value into its section and saves the "
                  "result, once. If saving fails, this run still uses the moved values and the next start tries "
                  "again. Settings AnyCam no longer has are dropped."],
                 ["Push Notifications", "feed_alert_push (off by default). At each alert AnyCam asks Home "
                  "Assistant for its notify services and uses every mobile_app one, so no names are typed. The "
                  "log names who it was sent to, or says that no phone was found."],
                 ["Descriptions", "19 descriptions cut to 17 to 39 percent of their words."]],
                [1.5 * inch, 5.1 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates. Gate 6 now reads sections, and also fails on a "
                  "setting outside a section or listed in a different order."],
                 ["Python integration", verdict("PASS"), "989 of 989; KA5 rewritten, KA20 new. KA20's check of the "
                  "move itself needs jq, which the test PC does not have; the next row covers it."],
                 ["Settings move", verdict("PASS"), "run.sh with bashio 0.20.0 against a stand-in Supervisor: "
                  "changed values kept, saved once, second start does nothing; a refused save still runs with the "
                  "right values."],
                 ["JavaScript page checks", verdict("PASS"), "274 of 274."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1, exceptions", "Network calls", verdict("PASS"), "A failed service list or push is "
                  "logged; the Home Assistant notification still goes out first."],
                 ["Part 1, async", "No blocking calls", verdict("PASS"), "The service list uses the existing "
                  "async Home Assistant call."],
                 ["Part 2", "Page script", verdict("PASS"), "One text changed, set with textContent."],
                 ["Dependencies", "Least external software", verdict("PASS"), "None added; jq ships with bashio."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No overlay changed; the tab is Home Assistant's."],
                 ["Logging", "Verbose", verdict("PASS"), "The move and each push are logged."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["config.yaml, translations/en.yaml", "Sections, the push switch, short descriptions."],
                 ["run.sh", "Moves old settings; reads settings by section."],
                 ["anycam_feed.py, camera_discovery.py", "Push to every phone with the app."],
                 ["page_script.py", "The cog menu's text about phones."],
                 ["verify_release.py, tests/test_server.py", "Gate 6 and tests for sections."]],
                W_FILES)]
    s += [h1("Not changed")]
    s += bullets(["A real push to a phone was not sent; the tests check which services are called.",
                  "Going back to 4.7.0 or older starts from that version's default settings."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
