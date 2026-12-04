"""Stamp content hashes into site/index.html asset URLs for deployment (GL-08).

  python scripts/stamp_assets.py            # rewrites site/index.html in place

Each local stylesheet or script reference becomes `name?v=<sha256 prefix>`, so a
browser fetches new code as soon as any asset changes, instead of relying on a
hand-edited version string. The Pages workflow runs this on the artifact only,
after the checked files are recorded; the committed index.html is unchanged.
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
ASSET_REF = re.compile(r'(?P<attr>href|src)="(?P<name>[A-Za-z0-9_-]+\.(?:css|js))(?:\?v=[^"]*)?"')


def stamp(site: Path = SITE) -> dict[str, str]:
    index = site / "index.html"
    html = index.read_text(encoding="utf-8")
    stamped: dict[str, str] = {}

    def repl(m: re.Match[str]) -> str:
        asset = site / m["name"]
        if not asset.is_file():
            raise SystemExit(f"index.html references missing asset {m['name']}")
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()[:12]
        stamped[m["name"]] = digest
        return f'{m["attr"]}="{m["name"]}?v={digest}"'

    out = ASSET_REF.sub(repl, html)
    if not stamped:
        raise SystemExit("No local assets found to stamp in index.html")
    index.write_text(out, encoding="utf-8")
    return stamped


if __name__ == "__main__":
    for name, digest in stamp().items():
        print(f"{name}?v={digest}")
    sys.exit(0)
