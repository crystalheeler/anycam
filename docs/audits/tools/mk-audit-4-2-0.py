"""Audit report for AnyCam 4.2.0 — B92, B93, B89, B90, B82, B83, B94.

    python docs/audits/tools/mk-audit-4-2-0.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.2.0 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B92, B93, B89, B90, B82, B83, B94 - tag 4.2.0" % DATE, S_SUB),
         p("Scope confirmed by CrystalHeeler on 2026-10-30: B92 and B93, with B89, B90, B82 and B83; the OUI list stays "
           "out of the add-on (its monthly download is accepted). B94 was found while building B92 and fixes the "
           "release gate only. Cause found on 30 Oct (Test System B, phone on mobile data): the live video went "
           "srflx to srflx, the phone's public address to the add-on's public address, through go2rtc's default STUN "
           "servers. No port was open: the add-on's public port changed on each of 7 connections and was never "
           "28555. CrystalHeeler: AnyCam must work with no internet and use only the routes the network gives, and "
           "must not depend on any VPN.")]
    s += [h1("The changes"),
          table([["Item", "Change"],
                 ["B92", "go2rtc: ice_servers: [] (its default was stun.cloudflare.com and stun.l.google.com). The page's "
                  "player class: iceServers: [] (the vendored video-rtc.js keeps the same 2 servers; the class replaces "
                  "them). hls.js 1.5.7 from the npm package (sha512 checked, Apache-2.0 licence shipped) in www/, served "
                  "at /static/hls.min.js from an allowlist, loaded only when a camera uses HLS; before, the page loaded "
                  "it from cdn.jsdelivr.net. get_local_ip(): a TEST-NET-1 route lookup (nothing sent), else the first "
                  "private interface address; before, it aimed at a public DNS address."],
                 ["B93", "anycam_net.py reads ip -j addr show up. go2rtc gets filters: ips with the private addresses: "
                  "RFC 1918, shared 100.64/10 and IPv6 ULA; not loopback, link-local or public; not docker*, hassio, "
                  "veth*, br-*, 172.30.32.0/23 or 172.30.232.0/23. go2rtc's default hides all of 172.16.0.0/12 as "
                  "Docker, so it never offered a VPN address in that range; its README says this cannot be disabled, "
                  "but its code replaces the rule with an address list. A change seen at 2 checks 60 s apart restarts "
                  "go2rtc. With no address found, go2rtc picks (still with no STUN)."],
                 ["B89", "_liveModeRestart stops each card's player with _cardLiveTeardown: no failure report and no "
                  "still pictures, so the add-on no longer opens a camera directly on a mode change."],
                 ["B90", "_playDiagLater sends nothing when both the WebRTC and the MSE connection are closed."],
                 ["B82", "-probesize 32 and -analyzeduration 0 only for a direct camera read; go2rtc's copy gets the "
                  "normal probe. -reorder_queue_size 1 stays for both."],
                 ["B83", "Before the no-video fall-back, the page reads the cause from WebRTC's numbers or MSE's buffer: "
                  "5% or more packets lost (network advice), video with no picture (codec advice), or nothing (both). "
                  "The add-on log line matches."],
                 ["B94", "verify_release.py CONTRACTS named _go2rtc_config twice; Python keeps the last list, so from "
                  "3.8.2 to 4.1.2 gate 2 checked only the ffmpeg pin, not the module allowlist, the API password, "
                  "local_auth or the RTSP password. Merged, and the gate fails on a name listed twice."]],
                [0.7 * inch, 5.9 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates. New in gate 3: no outside host, STUN/TURN server or "
                  "public IP in the add-on; proved to flag the 4.1.2 code (cdn.jsdelivr.net, 8.8.8.8). New in gate 2: "
                  "no contract listed twice; proved to flag the 4.1.2 gate file."],
                 ["Python integration", verdict("PASS"), "863 of 863; AZ1-AZ7: address filter, go2rtc config, local "
                  "address with no route, hls.js route, address watch (a change and a short drop), log hints, probe."],
                 ["JavaScript behaviour", verdict("PASS"), "235 of 235; B89 restart, B83 causes and advice, B90 and B92 "
                  "source checks. 7 watchdog tests wait one step longer (the cause is read first)."],
                 ["Visual (rule 10)", verdict("PASS"), "The longest new toast (no video arrived, both advices) at "
                  "375x812, 812x375 and 1366x768: inside the screen, wrapped, no page scroll."],
                 ["Field", verdict("NOTED"), "Not run."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Not tested"),
          *bullets(["<b>go2rtc with filters: ips on a real Pi.</b> Read from go2rtc 1.9.14's source (pkg/webrtc/api.go); "
                    "not run against a real VPN interface. The field test shows the offered addresses in LIVE-DIAG.",
                    "<b>ip -j addr on Home Assistant OS.</b> iproute2 6.1.0 is in the image; the JSON form was not run "
                    "there. A failed read leaves go2rtc to pick its addresses, still with no STUN.",
                    "<b>The address watch's restart</b> of go2rtc on a real interface change.",
                    "<b>hls.js</b> on a real HLS camera (none on the test systems).",
                    "<b>B82 and B89</b> on the Microseven; <b>B83</b> on a real lossy link."])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 6 security", "Allowlists at the boundary", verdict("PASS"), "/static serves only named files."],
                 ["Part 1.4", "No blocking I/O in async code", verdict("PASS"), "ip and file reads in the thread pool."],
                 ["Part 1.9", "Narrow exceptions", verdict("PASS"), "OSError, SubprocessError, ValueError."],
                 ["Rule 10", "Overlays fit every screen", verdict("PASS"), "The toast, measured at three sizes."],
                 ["Rule 7", "Version and scope confirmed", verdict("PASS"), "CrystalHeeler, 2026-10-30."],
                 ["File names", "Dashes", verdict("PASS"), "anycam_net.py keeps underscores: other code imports it."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses; tests use made-up ones."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["anycam_net.py (new)", "B93 address list; B92 local address."],
                 ["anycam_go2rtc.py", "B92 no STUN; B93 address list and watch; B83 log hints."],
                 ["page_script.py", "B92 player and hls.js on demand; B89; B90; B83."],
                 ["anycam_page.py, camera_discovery.py", "No CDN script; the /static route; version."],
                 ["anycam_scan.py, anycam_snap.py", "B92 local address; B82 probe."],
                 ["www/hls.min.js, www/hls-js-LICENSE.txt (new)", "hls.js 1.5.7 and its licence."],
                 ["verify_release.py", "B92 check; B94."],
                 ["Dockerfile, anycam_modules.py, package_release.py", "The new files."],
                 ["tests/", "AZ1-AZ7; page checks."],
                 ["CHANGELOG.md, config.yaml, CLAUDE.md, docs", "4.2.0; the module list; the plan."]], W_FILES)]
    return s


if __name__ == "__main__":
    path = build("4.2.0", story(), "anycam-4.2.0-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
