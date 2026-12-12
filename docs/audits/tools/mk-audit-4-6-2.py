"""Audit report for AnyCam 4.6.2 - B113, AnyCam's patched go2rtc build.

    python docs/audits/tools/mk-audit-4-6-2.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from audit_lib import (DATE, S_SUB, S_TITLE, W_BP, W_FILES,
                       build, bullets, h1, p, table, verdict)
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph


def story():
    s = [Paragraph("AnyCam 4.6.2 Audit Report", S_TITLE),
         Paragraph("Release audit - %s - B113 - tag 4.6.2" % DATE, S_SUB),
         p("Found on test system B on 11 December 2026: opening Enhanced View on an ESP32 board crashed go2rtc, "
           "which stopped every live view and live motion detection for about 8 seconds. Enhanced View then "
           "showed snapshots and blamed the camera. CrystalHeeler chose to fix go2rtc itself and ship it "
           "prebuilt, rather than work around it in the camera firmware.")]
    s += [h1("Cause"),
          table([["Crash", "What go2rtc 1.9.14 did"],
                 ["panic: slice bounds out of range [:132] (pkg/mjpeg/rtp.go:39)",
                  "RTPDepay treats the first RTP/JPEG packet a new viewer gets as the start of a picture and, for "
                  "Q >= 128, reads 128 bytes of quantization tables from it without checking the fragment offset. "
                  "A viewer that joins mid-picture and first gets a short last fragment (78 bytes here) reads past "
                  "its end. Still in 1.9.15 and 1.10.0; reported as AlexxIT/go2rtc#2846."],
                 ["fatal error: concurrent map read and map write (internal/streams/api.go:46)",
                  "GET /api/streams reads the streams map without its lock while PUTs write it; after the restart "
                  "the add-on registered its streams again and hit it. Still in 1.9.15 and 1.10.0."]],
                [2.4 * inch, 4.2 * inch])]
    s += [h1("The change"),
          table([["Item", "Change"],
                 ["go2rtc/patches/0001", "Drop fragments until offset 0; a fragment at offset 0 always starts a "
                  "new picture; length checks before every slice. Adds two Go tests."],
                 ["go2rtc/patches/0002", "Get() and a locked snapshot() for the API's reads. Adds a race test."],
                 ["go2rtc/build.sh", "Go 1.25.14 (checksum), official v1.9.14 (commit checked), patches, go test "
                  "-race and go vet, then upstream's flags: CGO_ENABLED=0, -ldflags \"-s -w\", -trimpath."],
                 ["Dockerfile", "Downloads go2rtc_linux_arm64 or _amd64 from this repository's go2rtc-1.9.14-anycam.1 "
                  "release; SHA-256 pinned and checked; -version run as before."],
                 ["verify_release.py", "Gate 7 checks the pins against the release and go2rtc/SHA256SUMS, and "
                  "that the build files exist."]],
                [1.5 * inch, 5.1 * inch])]
    s += [h1("Measurement"),
          table([["Check", "Result"],
                 ["Patch tests, unpatched v1.9.14", "Mid-frame short tail panics; race test reports DATA RACE."],
                 ["Patch tests, patched, -race", "pkg/mjpeg and internal/streams pass; go vet clean."],
                 ["Patched amd64 against a live ESP32 board", "One viewer kept on the RTSP stream, a second joined "
                  "and left 150 times: go2rtc answered its API after every join, no panic or fatal line, MJPEG "
                  "pictures played."],
                 ["Release assets", "Downloaded digests match the pins (arm64 91a0bb89..., amd64 49ae5d55...)."]],
                [2.6 * inch, 4.0 * inch])]
    s += [h1("Tests run"),
          table([["Suite", "Result", "Scope"],
                 ["Release gate", verdict("PASS"), "Eight gates, with the new go2rtc digest checks."],
                 ["Python integration", verdict("PASS"), "942 of 942; new JJ1 to JJ5."],
                 ["JavaScript page checks", verdict("PASS"), "268 of 268."],
                 ["Card", verdict("PASS"), "5 of 5."],
                 ["Home Assistant integration", verdict("PASS"), "22 of 22 on 2026.10.4."]],
                [1.5 * inch, 0.7 * inch, 4.4 * inch])]
    s += [h1("Best-practices compliance"),
          table([["Standard", "Check applied", "Result", "Note"],
                 ["Part 1.18", "Measure first", verdict("PASS"), "Crash traced in the log; reproduced in a test."],
                 ["Supply chain", "Pinned, rebuildable", verdict("PASS"), "Source commit, Go toolchain and "
                  "binaries all checksum-pinned; MIT license shipped."],
                 ["Rule 9 (privacy)", "New text", verdict("PASS"), "No names or addresses."],
                 ["Rule 10", "Overlay fit", verdict("PASS"), "No layout change."]],
                W_BP)]
    s += [h1("Files changed"),
          table([["File", "Change"],
                 ["go2rtc/ (new)", "Patches, build.sh, SHA256SUMS, LICENSE, README."],
                 ["Dockerfile, verify_release.py, package_release.py", "Own go2rtc release; gate; zip carries go2rtc/."],
                 ["tests/test_server.py", "JJ1 to JJ5."],
                 ["camera_discovery.py, config.yaml, CHANGELOG.md, docs", "4.6.2; the plan."]],
                W_FILES)]
    s += [h1("Not changed")]
    s += bullets(["Enhanced View still says the camera did not answer when go2rtc itself restarts; with the "
                   "crash fixed this should no longer happen, and the wording is a separate item.",
                   "The ESP32 boards' frame rate (about 5 a second): a firmware and radio limit, measured "
                   "separately."])
    return s


if __name__ == "__main__":
    path = build("4.6.2", story(), "anycam-4.6.2-audit-report.pdf")
    print("wrote", path.name, round(path.stat().st_size / 1024, 1), "KB")
