"""Audit report for AnyCam 4.3.1 — B97, B98, B99, B100.

    python docs/audits/tools/mk-audit-4-3-1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.3.1 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B97, B98, B99, B100 - tag 4.3.1" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-12-06: B97 to B100, found in the 4.3.0 new-install log of "
           "Test System A (2026-12-05), and B95 moved to Later. The log showed: the Microseven card asked for live "
           "video 1 s after the login, while AnyCam's codec check held the camera; go2rtc gave no answer in 10 s; "
           "the card used still pictures from the 3840-wide stream, 10 a second, for the rest of the log. "
           "CrystalHeeler saw the picture skip and jump after about 1 minute.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B97 login check", "LOGIN_CHECKS (anycam_go2rtc.py) holds a camera while the codec check runs after "
                  "an ONVIF login (_login_check, anycam_credentials.py); the mark ends in a finally. "
                  "/api/go2rtc/card answers {ok: false, wait_ms: 3000}; the card shows \"Checking the camera after "
                  "its login\" and asks again, with no still pictures and no failure report."],
                 ["B97 no answer", "A WebRTC player with no remote description after 15 s: cause \"the camera did "
                  "not answer\", with advice that names the camera, not the network, in the page and the log. "
                  "The card tries live again after 1 minute, by a timer. Before, the 5-minute retry ran only when "
                  "the page was built again."],
                 ["B98", "_card_snap_stream: a card's still pictures read the smallest measured RTSP stream "
                  "narrower than the main stream, never MJPEG, HTTP or a stream of unknown width. Not with a "
                  "hardware decoder chosen for another codec. A sub-stream run with no picture sets "
                  "card_sub_failed, and the card uses the main stream from then on."],
                 ["B99", "mdns_is_answer: only answers (QR bit) count, and never from the add-on's own interface "
                  "addresses, internal ones included. The Pi and the Supervisor's gateway were listed before."],
                 ["B100 frame rate", "_probe_fps: the average, then the stated rate, each only within 1-120; else 0, "
                  "which means unknown. The Microseven's 4K stream measured 0.2."],
                 ["B100 RTSP walk", "The Hikvision's reset on its third stream, and the Microseven's on its second, "
                  "came after a TEARDOWN on the same connection: both cameras close it then. The walk now opens one "
                  "new connection, after the camera's turn in the connection gate (reconnect_wait_s = the brand "
                  "cooldown), with a fresh login challenge, and records no reset. Before, the Hikvision got a 30 s "
                  "cooldown for 5 minutes."]],
                [1.2 * inch, 5.4 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, including the network check of the build inputs."],
                 ["Python integration", verdict("PASS"), "908 of 908. New: BB1-BB3 (login check answer, mark ends "
                  "after an error, log hint), BB4-BB5 (card stream choice, hardware decoder, fall-back), BB6 (mDNS "
                  "answer bit and own addresses), BB7 (frame rate), BB8 (a fake RTSP server that resets after the "
                  "first SETUP: the second address passes on a new connection, no reset counted)."],
                 ["JavaScript behaviour", verdict("PASS"), "241 of 241. New: the card waits for the login check, then "
                  "goes live; \"the camera did not answer\" and its advice; the 1-minute retry timer."],
                 ["Field", verdict("NOTED"), "Not run."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>A real Microseven login.</b> The wait and the retry were tested against stand-ins; the "
                    "camera's own timing was not.",
                    "<b>The Pi's processor load with B98.</b> Fewer pixels to decode is expected to stop the skipping; "
                    "it was not measured.",
                    "<b>The mDNS change on a real network.</b> A real mDNS camera's answer has the QR bit by the "
                    "standard (RFC 6762); none was on the test network.",
                    "<b>The new RTSP connection on real cameras.</b> Tested against a fake server that resets the "
                    "connection after a SETUP.",
                    "<b>The page in a browser.</b> The new card text and timer ran in the Node.js page tests only."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"),
                  "The RTSP walk and the mDNS scan already run in threads; the gate wait sleeps there."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"), "ValueError, OSError; the walk keeps its own."],
                 ["Part 6 security", "No new outside connection", verdict("PASS"),
                  "Camera connections only, through the connection gate."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-12-06."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses; tests use made-up ones."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_go2rtc.py", "B97 LOGIN_CHECKS, card answer, log hint; B98 _card_snap_stream."],
                 ["anycam_credentials.py", "B97 _login_check; B100 cooldown to the RTSP walk."],
                 ["anycam_snap.py", "B98 the card's stream choice and fall-back."],
                 ["anycam_probe.py", "B100 a new connection after a TEARDOWN close."],
                 ["anycam_scan.py", "B99 answers only, not from the add-on's addresses."],
                 ["camera_discovery.py", "B100 _probe_fps; version."],
                 ["page_script.py", "B97 login wait, cause and advice, 1-minute retry."],
                 ["tests/test_server.py, tests/test_page.mjs", "BB1-BB8; page checks B97."],
                 ["config.yaml, CHANGELOG.md, docs", "4.3.1; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.3.1", story(), "anycam-4.3.1-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
