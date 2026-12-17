"""Turn a copy of AnyCam's config.yaml into the AnyCam (Beta) add-on's.

    python docs/tools/beta-config.py <store-repo>/anycam-beta/config.yaml

The store repo carries two add-ons (CrystalHeeler, 2026-12-17): AnyCam gets
final releases only, AnyCam (Beta) gets release candidates. The Beta is the
same code under its own slug, so Home Assistant keeps it apart: its own /data,
its own panel. Both use the same ports and the same integration, so only one
may run at a time; the description says so.

Plain text edits on purpose: no YAML library, and the rest of the file stays
byte for byte as shipped. Every edit must match exactly once.
"""
import pathlib
import re
import sys

EDITS = [
    (r'^name: "AnyCam"$', 'name: "AnyCam (Beta)"'),
    (r'^slug: "camera_discovery"$', 'slug: "camera_discovery_beta"'),
    (r'^panel_title: AnyCam$', 'panel_title: AnyCam Beta'),
    (r'^description: "', 'description: "Release candidates of AnyCam for testing. '
                         'Stop AnyCam before you start this one. '),
]


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = pathlib.Path(sys.argv[1])
    text = path.read_text(encoding="utf-8")
    for pattern, repl in EDITS:
        text, n = re.subn(pattern, lambda m, r=repl: r, text, flags=re.MULTILINE)
        if n != 1:
            print(f"beta-config: {pattern!r} matched {n} times, expected 1")
            return 1
    version = re.search(r'^version:\s*"(.+?)"', text, re.MULTILINE).group(1)
    if "-rc" not in version:
        print(f"beta-config: version {version} is not a release candidate")
        return 1
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"beta-config: {path} is AnyCam (Beta) {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
