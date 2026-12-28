"""Audit report for AnyCam 4.7.4 - Enhanced View closes without a connection (B118).

    python docs/audits/tools/mk-audit-4-7-4.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "4.7.4"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - B118 - tag %s" % (DATE, VERSION), S_SUB),
         p("On test system B, a phone changed from cellular to Wi-Fi with Enhanced View open. The X then left a "
           "black screen. CrystalHeeler ordered the fix on 27 December 2026.")]
    s += [h1("Cause and fix"),
          table([["Cause in 4.7.3", "4.7.4"],
                 ["closeFocus stopped the video, then waited for the add-on's answer to DELETE /snap/focus before "
                  "it hid Enhanced View. With no connection that request can hang for minutes. The log shows the "
                  "request never arrived.",
                  "Enhanced View hides at once. The request runs in the background: 5 s limit, sent again after "
                  "3 s, up to 20 times, and ended when Enhanced View opens again."],
                 ["The snapshots in Enhanced View waited for the same request.", "They start at once."]],
                [3.3 * inch, 3.3 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates."],
                 ["Python integration", verdict("PASS"), "992 of 992."],
                 ["JavaScript page checks", verdict("PASS"), "299 of 299; 6 new for B118: no answer, time limit, "
                  "sent again, stops when done, stops when reopened, gives up."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 2, async hygiene", "Stale work, time limits", verdict("PASS"), "One request at a time; an old "
                  "one is aborted and its timer cleared."],
                 ["Part 2, errors", "No unhandled rejection", verdict("PASS"), "A failed request counts as a failed "
                  "try."],
                 ["Part 6, security", "What is exposed", verdict("PASS"), "No new endpoint."],
                 ["Dependencies", "Least external software", verdict("PASS"), "None added."],
                 ["Rule 9 (privacy)", "Whole release", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No layout change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["page_script.py", "The background request; closeFocus and the snapshots no longer wait."],
                 ["tests/test_page.mjs", "Six checks."]],
                W_FILES)]
    s += [h1("Not tested")]
    s += bullets(["Not yet repeated on a phone that changes networks; the checks simulate a request with no answer.",
                  "If the page itself is closed before the request arrives, the add-on is not told, as before."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
