"""Audit report for AnyCam 4.3.0 — B96 (the log) and C37 (storage limits).

    python docs/audits/tools/mk-audit-4-3-0.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.3.0 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B96, C37 - tag 4.3.0" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-05: B96 (the three log changes, the 7-day log file and the "
           "Diagnostics switch) and C37 (storage warning, Overwrite or Stop). Version 4.3.0 named by CrystalHeeler. "
           "C37 answers: Overwrite is the default, the limits are of the whole disk, the settings are in the "
           "Configuration tab. B96 measure (Test System B log of 2 Nov 2026): 1,345 lines an hour in normal running, "
           "62% DEBUG, so Home Assistant's 10,000-line export held about 5 hours; while the DVR was off, 974 lines an "
           "hour above DEBUG.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B96 log level", "log_debug is false by default in config.yaml. An install where it is on keeps it on "
                  "(the Supervisor keeps saved options)."],
                 ["B96 motion lines", "The minute lines (largest change, zones) and the explanation lines (one picture, "
                  "passing light, light change, lamp, infrared/colour switch, object, start called off) are DEBUG. INFO "
                  "gets one line per camera every 15 minutes: comparisons, largest change and its threshold, zone peaks, "
                  "recordings, and counts of why the rest did not record. A recording start is one line with its zone. "
                  "Model on the 2 Nov log: 103 lines an hour, about 4 days in 10,000 lines."],
                 ["B96 repeats", "A logger filter on WARNING and above: two messages are the same when they differ only "
                  "in numbers and 0x addresses; IP addresses and camera names stay, so each camera keeps its lines. The "
                  "first shows; repeats within 30 minutes are held; the next one after that shows with the count."],
                 ["B96 log file", "A TimedRotatingFileHandler behind a QueueListener thread writes /config/logs/anycam.log, "
                  "one file a day, 7 kept, dates in each line, passwords removed by the same filter as the console. "
                  "config.yaml maps addon_config read-write. DEBUG lines stop for the day past 50 MB in one file. "
                  "GET /api/logfile streams all days oldest first as anycam-log-<date>-<time>.log."],
                 ["B96 Diagnostics", "GET/POST /api/diagnostics; on = DEBUG passes the level filter for 24 hours, saved "
                  "in /data/diagnostics.json across a restart; off on request or when the time ends. Storage tab button; "
                  "disabled with a note when log_debug is on."],
                 ["C37", "New anycam_disk.py. Settings storage_warning_pct (50), storage_full_pct (75), "
                  "storage_full_action (overwrite|stop). A check every 60 s and before each recording, per disk (st_dev) "
                  "of the recordings folder and each armed camera's folder. Warning: one persistent_notification, "
                  "dismissed 5 points below. Overwrite: delete AnyCam-named .mp4/.mkv files, oldest first, to the full "
                  "limit less 5; never the settings copies, a file changed in the last 2 minutes, a file in the Remote "
                  "Storage queue or another name. Nothing left, or Stop: no new recording until below the limit, one "
                  "notification. The Storage tab's bar shows the limits and a stop."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "894 of 894. New: K6-K7 (15-minute line), AU2 (zone line at "
                  "DEBUG), BA1-BA10 (repeat limit, log file and download, Diagnostics, warning, Overwrite, nothing "
                  "left, Stop, recorder refusal, limits, run.sh). The tests now run with DEBUG on, because the "
                  "explanation lines they read are DEBUG; the level checks turn it off. A stand-in answers the disk "
                  "check, as for go2rtc and ffmpeg: the test PC's own disk is 97% full."],
                 ["JavaScript behaviour", verdict("PASS"), "235 of 235."],
                 ["Timing flakes", verdict("NOTED"), "AQ5 and N9 each failed once in 6 runs on this PC, then passed: both "
                  "check a 10-second window and the PC stalled. Neither touches B96 or C37."],
                 ["Field", verdict("NOTED"), "Not run."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>The addon_config folder on Home Assistant OS.</b> The mapping follows the Supervisor's "
                    "documentation; the log file's path there was not seen on a real system.",
                    "<b>Home Assistant notifications.</b> The calls are the ones the night check already uses; the "
                    "storage notifications and their removal were tested against a fake Home Assistant.",
                    "<b>Overwrite on a real full disk</b> and on a network share (a camera's own recording folder).",
                    "<b>The Storage tab's new buttons and the longer bar label</b> were not looked at in a browser. "
                    "The bar wraps (flex-wrap); no overlay changed.",
                    "<b>The log volume.</b> The 103 lines an hour come from a model run on the 2 Nov log, not from a "
                    "running 4.3.0."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6 security", "Delete only what AnyCam wrote", verdict("PASS"),
                  "Name pattern, camera folders only, settings and queue kept."],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"),
                  "Disk checks, deletes and log reads in threads; log writes in a QueueListener thread."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"), "OSError, ValueError, aiohttp errors."],
                 ["Part 1.11", "Logging", verdict("PASS"), "Passwords removed in the file too; repeats limited."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-05."],
                 ["File names", "Dashes", verdict("PASS"),
                  "anycam_disk.py keeps underscores: other code imports it. Log files use dashes."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses; tests use made-up ones."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_disk.py (new)", "C37 checks, warning, Overwrite, Stop."],
                 ["camera_discovery.py", "B96 repeat filter, log file, Diagnostics, /api/logfile; C37 settings, "
                  "loop; version."],
                 ["anycam_motion.py", "B96 15-minute line, DEBUG explanations, one start line; C37 check before a "
                  "recording."],
                 ["anycam_storage.py, page_script.py, anycam_page.py", "Limits on the bar; Download Log; Diagnostics."],
                 ["config.yaml, run.sh, translations/en.yaml", "Three storage settings; log_debug off; addon_config."],
                 ["Dockerfile, anycam_modules.py, CLAUDE.md", "The new file."],
                 ["tests/test_server.py", "K6-K7, AU2, BA1-BA10; DEBUG on for the run; disk stand-in."],
                 ["CHANGELOG.md, docs", "4.3.0; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.3.0", story(), "anycam-4.3.0-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
