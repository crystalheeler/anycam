"""Wait until everybody can download a version's image, before the store offers it.

    python docs/tools/wait-image.py <version> [minutes]

A user's Raspberry Pi never builds AnyCam (CrystalHeeler, 2026-12-30):
.github/workflows/image.yml builds the image when the version's tag is pushed.
This asks ghcr.io without a login, as Home Assistant does, for both kinds of
computer. Exit code 1: the version must not go to the store.
"""
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
WANTED = {"arm64", "amd64"}
KINDS = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"


def built_for(name: str, version: str) -> set[str]:
    """The kinds of computer the image is there for."""
    def get(url: str, **headers: str) -> dict:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
            return json.load(r)

    token = get(f"https://ghcr.io/token?scope=repository:{name}:pull")["token"]
    index = get(f"https://ghcr.io/v2/{name}/manifests/{version}", Authorization=f"Bearer {token}", Accept=KINDS)
    return {m["platform"]["architecture"] for m in index["manifests"]}


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    image = re.search(r'^image: "ghcr\.io/(.+)"$', (ROOT / "config.yaml").read_text(encoding="utf-8"), re.M).group(1)
    end, why = time.monotonic() + 60 * float(sys.argv[2] if len(sys.argv) == 3 else 25), ""
    while True:
        try:
            have = built_for(image, sys.argv[1])
            if WANTED <= have:
                print(f"{image}:{sys.argv[1]} can be downloaded ({', '.join(sorted(have))})")
                return 0
            why = f"only for {sorted(have)}"
        except (OSError, KeyError, ValueError) as e:
            why = str(e)
        if time.monotonic() > end:
            print(f"{image}:{sys.argv[1]} cannot be downloaded: {why}. NOT ready for the store.")
            return 1
        time.sleep(15)


if __name__ == "__main__":
    sys.exit(main())
