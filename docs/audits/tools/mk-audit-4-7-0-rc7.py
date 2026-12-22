"""Audit report for AnyCam 4.7.0-rc1 - feed health (C39, C40, C41), official go2rtc 1.11.0,
and the AnyCam (Beta) add-on (F14).

    python docs/audits/tools/mk-audit-4-7-0-rc7.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph

VERSION = "4.7.0-rc7"


def story():
    s = [Paragraph("AnyCam %s Audit Report" % VERSION, S_TITLE),
         Paragraph("Release candidate audit - %s - C39, C40, C41, F14 - tag %s" % (DATE, VERSION), S_SUB),
         p("CrystalHeeler asked on 16 December 2026 for a red, yellow or green light on every feed, a Home "
           "Assistant alert when a feed is down longer than a set time (5 seconds to 24 hours, overall in the "
           "Configuration tab and per camera), and the text \"Detected Keyframe Interval: Every N seconds\" in "
           "Enhanced View. He also approved moving to the official go2rtc 1.11.0, and a second store add-on, "
           "AnyCam (Beta), that carries release candidates so he can test them from the store.")]
    s += [h1("Design"),
          table([["Part", "How it works"],
                 ["Feed light (C39)", "anycam_feed.py polls go2rtc's /api/streams each second. Pre-warm keeps every "
                  "RTSP camera connected, so each stream's bytes received is a live signal. Red: no bytes from any "
                  "stream for 5 s. Yellow: a gap of 3 s or more, a reconnect (producer changed or bytes went back) "
                  "or a stream down in the last 10 minutes, or 3 poor seconds in Enhanced View. Green otherwise. "
                  "Grey: not watched (pre-warm off or no relay). A camera paused by pre-warm is rechecked every "
                  "60 s and stays red until it answers. A tap on the light says why."],
                 ["Feed-lost alert (C40)", "Setting feed_alert_after (off, 5s to 24h; default 1min) and a per-camera "
                  "choice in the cog (follow the setting, off, or its own time), kept in /data/feed_alerts.json. "
                  "After the delay: a persistent notification (one id per camera, replaced when the feed is back), "
                  "the notify services in feed_alert_notify, and feed_lost / feed_restored events through the "
                  "integration (1.0.3)."],
                 ["Keyframe interval (C41)", "When Enhanced View plays, ffprobe reads packet flags from go2rtc's "
                  "local RTSP relay until 4 keyframes or 40 s; at most 2 runs at once; result kept 10 minutes. "
                  "Shown as \"Detected Keyframe Interval: Every 2 seconds\", or a range when it varies."],
                 ["go2rtc 1.11.0", "Official binaries, SHA-256 pinned and checked against the GitHub release by "
                  "gate 7; the player www/video-rtc.js is 1.11.0's. 1.11.0 contains both fixes 4.6.2 patched in "
                  "(mid-frame RTP JPEG join, streams map lock), so go2rtc/ and its build are gone."],
                 ["AnyCam (Beta) (F14)", "Same zip, store folder anycam-beta/, slug camera_discovery_beta, set by "
                  "docs/tools/beta-config.py. _build/publish-beta.cmd tags the branch, makes a GitHub pre-release "
                  "and updates only the Beta. The integration counts the Beta as AnyCam. CLAUDE.md rule 13."]],
                [1.5 * inch, 5.1 * inch])]
    s += [h1("rc2: ESP32 boards"),
          p("In rc1 an RTSP MJPEG camera was not pre-warmed, so the two CamProxy boards on test system B showed "
            "a grey light and got no alert once a fresh scan stored their format. Their own status pages showed "
            "that 4.6.3 had kept both connected all the time (unknown format): one streamed 2.6 days at about "
            "24 fps with no Wi-Fi drop, no Bluetooth scan restart and at least 28 KB of internal memory free. "
            "CrystalHeeler chose to keep them connected. rc2 lets RTSP MJPEG through for pre-warm only "
            "(keep_mjpeg); cards still play the board's own MJPEG. Test KA13."),
          h1("rc3: busy boards asked for a login (B114)"),
          p("After the rc2 update on test system B, the check scan probed both boards while pre-warm held "
            "them. A raw RTSP test showed a CamProxy board answers one client only: a second DESCRIBE gets no "
            "reply until the first client leaves. The scan read the silence as a password request. CrystalHeeler "
            "chose: keep a known camera go2rtc receives video from at that moment, unprobed; and when a known, "
            "working camera gives no answer and no 401, keep it as it was. A new silent host still gets a login "
            "card (there is no 'unreachable' card, and hiding it could lose a real camera). The keyframe check "
            "also logs the I-frame spacing (ffprobe -skip_frame nointra) to explain the Microseven's 8.2 s "
            "keyframes against its I-frame setting of 25. Tests KA14, KA15."),
          h1("rc7: alerts use the card's name (B116)"),
          p("A feed alert read 'AnyCam: IPCAM is back': the alert used the camera's raw name, while its card shows "
            "the manufacturer for generic names. CrystalHeeler: alerts should use the labeled name. "
            "anycam_motion.display_name ports page_script's displayName and _isGenericCamName; feed alerts and the "
            "night-mode note use it. A name the user gave the camera is kept. Test KA19."),
          h1("rc6: ONVIF encoder settings, read only (C43)"),
          p("The Microseven sends a keyframe every 80 pictures (about 8 s) although its web page says I-frame 25. "
            "Its ONVIF service refuses GetVideoEncoderConfigurations without a login ('Sender not Authorized'), and "
            "only AnyCam holds that login. rc6 adds GET api/cameras/<id>/encoder: one GetVideoEncoderConfigurations "
            "call (Media1; Media2 attributes also parsed), WS-Security digest as the existing ONVIF calls use, no Set "
            "calls. It logs one line per stream with the GOV length and the seconds it means. Test KA18."),
          h1("rc5: board lights grey after a restart (B115)"),
          p("After the rc4 update on Test System B, both ESP32 boards stayed grey: go2rtc's pre-warm got "
            "'streams: EOF'. The card snapshot reader had started before go2rtc was ready, so it read the "
            "board directly and held its only RTSP slot. The B80 switch back to go2rtc's copy ran only after "
            "relay failures. rc5 also switches once when go2rtc is ready now (once per run, so a camera go2rtc "
            "will not take does not restart ffmpeg every 50 frames). Test KA17."),
          h1("rc4: live keyframe reading"),
          p("CrystalHeeler did not want a saved result: rc3 measured once and reused it for 10 minutes. rc4 "
            "measures while Enhanced View keeps asking (every 2 s) and updates at every keyframe over the last "
            "three intervals; it stops 10 s after the last ask. The cost is one ffprobe reading packet headers "
            "(no decoding) from go2rtc's local relay, not from the camera; at most 2 at once. Test KA16."),
          h1("Live measurement"),
          p("AnyCam's real supervisor, pre-warm, feed, keyframe and WebSocket code ran in a test container "
            "against go2rtc 1.11.0 and a second go2rtc acting as cameras (H.264 at 10 fps with a keyframe every "
            "20 pictures, RTP JPEG with one table, RTP JPEG with two tables)."),
          table([["Check", "Result"],
                 ["H.264 passthrough and ffmpeg copy (1.11.0 sends ffmpeg over NUT pipes)", "Both play; bytes "
                  "received counted; AnyCam's ffmpeg gate still works through execvp."],
                 ["Lights", "Green when steady; red 5 s after the camera stopped; yellow for 10 minutes after it "
                  "came back; grey with pre-warm off."],
                 ["Alert", "A 27 s outage with a 15 s delay: one lost and one back notification, notify call and "
                  "both events."],
                 ["Keyframes", "H.264: Every 2 seconds (20 pictures at 10 fps). MJPEG: Every 0.2 seconds."],
                 ["Browser paths", "WebSocket MSE plays H.264; WebSocket MJPEG plays the two-table JPEG stream "
                  "(21 pictures in 4 s)."],
                 ["One-table RTP JPEG", "No pictures in 1.11.0 (its depacketizer wants a 128-byte table block); "
                  "1.9.14 played it. CamProxy boards send two tables (RTP JPEG audit of CamProxy 1.1.1). Known "
                  "issue; ticket C42."]],
                [2.6 * inch, 4.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates; go2rtc 1.11.0 digests match the release."],
                 ["Python integration", verdict("PASS"), "985 of 985; new KA1 to KA19, JJ1 to JJ5 rewritten."],
                 ["JavaScript page checks", verdict("PASS"), "274 of 274; new KA1 to KA3."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22; the Beta slug counts as AnyCam."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.18", "Measure first", verdict("PASS"), "Light thresholds and keyframes checked on live "
                  "streams before release."],
                 ["Modules", "NEEDS binding, no cycles", verdict("PASS"), "anycam_feed.py binds its five names; "
                  "no duplicate top-level names (gate 1)."],
                 ["Dependencies", "Least external software", verdict("PASS"), "No new packages; ffprobe already "
                  "shipped; official go2rtc replaces a private build."],
                 ["Supply chain", "Pinned downloads", verdict("PASS"), "go2rtc SHA-256 pinned and checked."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "Lights are 13-15 px, inside the card and below the "
                  "safe area in Enhanced View; the cog section scrolls with the dialog."],
                 ["Logging", "Verbose", verdict("PASS"), "Lost, back and keyframe results logged."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_feed.py (new)", "Light, alerts, keyframes, three API routes."],
                 ["camera_discovery.py, anycam_modules.py, Dockerfile, run.sh, config.yaml, translations",
                  "Wiring; two settings; go2rtc 1.11.0."],
                 ["page_script.py, anycam_page.py", "Lights, tap text, keyframe line, cog alert choice."],
                 ["www/video-rtc.js", "go2rtc 1.11.0 player."],
                 ["ha_integration/anycam", "1.0.3: two events; Beta slug."],
                 ["verify_release.py, package_release.py, go2rtc/ (removed)", "Gate 7 for official go2rtc."],
                 ["docs/tools/beta-config.py, _build/publish-beta.cmd, CLAUDE.md", "Beta channel."],
                 ["tests", "KA server and page checks, JJ, the HA slug test."]],
                W_FILES)]
    s += [h1("Not changed")]
    s += bullets(["Cameras whose stored format is MJPEG are not relayed by go2rtc, so their light is grey "
                  "(as before; their live view does not use go2rtc).",
                  "AnyCam and AnyCam (Beta) cannot run at the same time; the Beta has its own camera list and "
                  "passwords.",
                  "The shelved keyframe request (C38) is not part of this release."])
    return s


if __name__ == "__main__":
    path = build(VERSION, story(), "anycam-%s-audit-report.pdf" % VERSION)
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
