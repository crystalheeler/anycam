"""Audit report for AnyCam 5.0.0-rc2 (Beta) - the deep scan's 14 findings.

    python docs/audits/tools/mk-audit-5-0-0-rc2.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "5.0.0-rc2"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release audit - %s - deep scan fixes - release candidate for AnyCam (Beta)" % DATE, S_SUB),
         p("A deep scan of AnyCam 4.7.4 found 14 problems. CrystalHeeler chose to fix all of them, in the 5.0.0 "
           "beta. This build is 5.0.0-rc1 plus those fixes; object recognition itself is unchanged.")]
    s += [h1("The 14 findings"),
          table([["No.", "Before", "Now"],
                 ["1", "A power cut could empty the camera list", "Files are swapped in whole; the version before is kept and used if one is damaged"],
                 ["2", "A removed camera kept recording", "It stops at once, and is armed again if a scan brings the card back"],
                 ["3", "Cancel during a scan dropped unsaved cards", "They stay, also after a scan error"],
                 ["4", "Moving a recording could overwrite another", "Refused with a reason; paths outside the folder too"],
                 ["5", "The Storage list froze the main loop: 0.54 s for 20,000 files", "0.03 s; the list is made in a thread"],
                 ["6", "Libraries with known security problems", "aiohttp 3.14.5, cryptography 51.0.1, Pillow 13.0.0, asyncssh 2.25.0"],
                 ["7", "Two stream checks left out the DVR channel", "The whole address is sent"],
                 ["8", "Networks in 172.16 to 172.31 were not scanned", "Only Home Assistant's own two are skipped"],
                 ["9", "ffmpeg's messages piled up: 11.2 MB per stream and day at one a second", "Under 0.1 MB; the log line counts the rest"],
                 ["10", "A dead camera was tried for ever", "It stops when nobody watches"],
                 ["11", "Enhanced View blocked other devices' still pictures", "No block; the lock ends 20 s after the page is gone"],
                 ["12", "A recorder could be left running", "It is ended"],
                 ["13", "HTTP pictures were asked for twice: 21 requests for 10", "11, one of them the check at the start"],
                 ["14", "SFTP sent the password before the key check", "The key is checked first"]],
                [0.4 * inch, 3.0 * inch, 3.2 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Python integration", verdict("PASS"), "1038 of 1038, with the new library versions on Python 3.11; 25 new."],
                 ["JavaScript page checks", verdict("PASS"), "301 of 301; 2 new."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["The deep scan's own checks", verdict("PASS"), "Run again on this code: none of the problems came back."],
                 ["5 simulated armed cameras", verdict("PASS"), "All live; longest pause 17 ms; processor and memory as in 4.7.4."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22, on Home Assistant 2026.10.4."],
                 ["Release gate", verdict("PASS"), "All 8 checks, run on the PC before publishing."]],
                [1.9 * inch, 0.7 * inch, 4.0 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["1.4 Async", "Event loop never blocked", verdict("PASS"), "The Storage list and moves run in a thread. Saving a settings file waits for the disk: a few small files, on user actions."],
                 ["1.10 Errors", "Damaged files", verdict("PASS"), "Set aside, never overwritten; the log says which version is used."],
                 ["1.11 Clean-up", "No program left behind", verdict("PASS"), "Removed cards and interrupted recordings are tested with real processes."],
                 ["6.1 Security", "Paths, server key, libraries", verdict("PASS"), "pip-audit: 1 open advisory, in Pillow's ImageMath, which AnyCam does not use."],
                 ["6.2 Dependencies", "Least external software", verdict("PASS"), "No new package; four updated."],
                 ["Rule 9 (privacy)", "Whole change", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No layout change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_host.py", "write_store and read_store, the safe files."],
                 ["camera_discovery.py, anycam_motion.py", "Safe files; removed cards; interrupted recordings."],
                 ["anycam_scan.py, anycam_net.py", "Cancelled scans; 172.x networks."],
                 ["anycam_storage.py, page_script.py", "Storage list, Move and Rename; Enhanced View's sign of life."],
                 ["anycam_snap.py, anycam_focus.py", "Dead cameras, double requests, ffmpeg's messages, the Enhanced View lock."],
                 ["anycam_probe.py, anycam_upload.py, anycam_ha.py", "The DVR channel; the SFTP key; safe files."],
                 ["Dockerfile", "Four library versions."],
                 ["tests/", "27 new checks; 3 older ones adapted to the new behaviour."]],
                W_FILES)]
    s += [h1("Not done or not tested")]
    s += bullets(["The finished image on a Raspberry Pi, and real cameras: that is what this release candidate is for.",
                  "FTPS uploads still do not check the server's certificate.",
                  "The smaller install, faster motion maths and page compression from the scan are left for later."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
