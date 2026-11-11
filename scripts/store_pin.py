#!/usr/bin/env python3
"""Print the KylinArtifacts pin (sha256 + filename) for one published asset.

`test/e2e/run_e2e.py` refuses an unpinned download, and a digest computed from
the file we just wrote would make its check a tautology. The pin has to come
from the store: `manifest.json` records the sha256 `kyart publish` uploaded for
every asset. This script is the bridge between that manifest and the
`KYLIN_PUBLISHED_*` environment the consumer stage exports.

    python3 scripts/store_pin.py --manifest "$KA_DIR/manifest.json" \
        --product kylinocr --version v0.1.0-rc1 --platform linux-x64
    # -> <sha256>  kylinocr-v0.1.0-rc1-linux-x64.tar.gz

Exit status is 1, with a message naming what was searched, when the product,
version or platform is absent, when more than one asset matches, or when the row
carries no valid digest. It never picks a "close enough" asset: a wrong pin has
to fail the consumer stage, not silently verify something else.
"""

import argparse
import json
import re
import sys

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# The filename is written into $GITHUB_ENV by the consumer stage, so a control
# character or a path separator here would corrupt the stage's environment.
FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
# Store slugs and the arch aliases a user may type name the same target.
PLATFORM_ALIASES = {"amd64": "x64", "x86_64": "x64"}


def fail(message):
    print("store-pin: " + message, file=sys.stderr)
    sys.exit(1)


def canon_platform(slug):
    """Map an arch alias (`linux-amd64`) onto the store slug (`linux-x64`)."""
    head, sep, tail = slug.rpartition("-")
    if not sep:
        return slug
    return head + "-" + PLATFORM_ALIASES.get(tail, tail)


def same_version(left, right):
    """Compare tags tolerantly on the leading `v` only (never on `.0` tails)."""
    strip = lambda value: value[1:] if value.startswith("v") else value
    return strip(left) == strip(right)


def select(manifest, product, version, platform):
    """Return `(sha256, filename)` for the one matching asset, or exit 1."""
    if not isinstance(manifest, list):
        fail("manifest is not a release list (schema drift?)")
    releases = [entry for entry in manifest
                if isinstance(entry, dict) and entry.get("product") == product]
    if not releases:
        known = sorted({str(entry.get("product")) for entry in manifest
                        if isinstance(entry, dict)})
        fail("no releases for product %r (manifest has: %s)"
             % (product, ", ".join(known) or "none"))
    matched = [entry for entry in releases
               if same_version(str(entry.get("version", "")), version)]
    if not matched:
        fail("no release for %s %s (store has: %s)"
             % (product, version,
                ", ".join(str(entry.get("version")) for entry in releases)))
    if len(matched) > 1:
        fail("%d releases match %s %s — refusing to guess"
             % (len(matched), product, version))
    release = matched[0]
    assets = [asset for asset in (release.get("assets") or [])
              if isinstance(asset, dict)]
    target = canon_platform(platform)
    same = [asset for asset in assets
            if canon_platform(str(asset.get("platform", ""))) == target]
    if not same:
        fail("no %s asset in %s %s (store has: %s)"
             % (platform, product, version,
                ", ".join(sorted(str(asset.get("platform")) for asset in assets))
                or "none"))
    if len(same) > 1:
        fail("%d assets match %s %s on %s (%s) — refusing to guess"
             % (len(same), product, version, platform,
                ", ".join(str(asset.get("filename")) for asset in same)))
    asset = same[0]
    digest = str(asset.get("sha256", "")).lower()
    if not SHA256_RE.match(digest):
        fail("asset %r carries no valid sha256 (%r) — refusing to pin"
             % (asset.get("filename"), asset.get("sha256")))
    filename = str(asset.get("filename") or "")
    if not filename:
        fail("%s %s on %s has no filename" % (product, version, platform))
    if not FILENAME_RE.match(filename):
        fail("asset filename %r is not a plain file name — refusing to pin"
             % filename)
    return digest, filename


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Resolve one published asset's sha256 pin from a "
                    "KylinArtifacts manifest.json.")
    parser.add_argument("--manifest", required=True,
                        help="path to the store checkout's manifest.json")
    parser.add_argument("--product", required=True,
                        help="store product/storage key, e.g. kylinocr")
    parser.add_argument("--version", required=True,
                        help="published version, e.g. v0.1.0-rc1")
    parser.add_argument("--platform", required=True,
                        help="store platform slug, e.g. linux-x64")
    args = parser.parse_args(argv)

    try:
        with open(args.manifest, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except OSError as exc:
        fail("cannot read manifest %s: %s" % (args.manifest, exc))
    except ValueError as exc:
        fail("manifest %s is not valid JSON: %s" % (args.manifest, exc))

    digest, filename = select(manifest, args.product, args.version, args.platform)
    print("%s  %s" % (digest, filename))
    return 0


if __name__ == "__main__":
    sys.exit(main())
