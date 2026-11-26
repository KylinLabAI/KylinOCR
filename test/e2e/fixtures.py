"""Fixture preparation for the cross-language E2E contract (plan §5).

Source files live in `test/core/testfiles/e2e/`. The builder discovers every
image in that folder and derives one RGB fixture per image in the system temp
folder; derived files are never committed. Every language sample reads the same
directory and the same format, so the byte stream — not the language — is the
variable:

    int32 width | int32 height | RGB HWC uint8 (width * height * 3)

`<name>.txt` sits next to `<name>.rgb` when a same-stem ground-truth label
exists, so the sample can score itself exactly like `test/core/run_test.py`.
Adding, removing or updating a source image changes the fixture set without a
code change. Kept fixture stems preserve the C02–C18 golden contract.
"""

import json
import shutil
import struct
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "test" / "core" / "testfiles" / "e2e"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def default_fixture_dir():
    return Path(tempfile.gettempdir()) / "KylinOCR" / "fixtures"


def _import_imaging():
    try:
        from PIL import Image  # noqa: F401
    except ImportError as error:  # pragma: no cover - host dependency
        raise SystemExit(
            "e2e fixtures need Pillow (pip install pillow): %s" % error
        )
    return Image


def _write_rgb(path, image):
    """Write `int32 w | int32 h | RGB` and return (width, height)."""
    image = image.convert("RGB")
    width, height = image.size
    data = image.tobytes()
    expected = width * height * 3
    if len(data) != expected:
        raise SystemExit("unexpected RGB buffer %d != %d for %s"
                         % (len(data), expected, path))
    with open(path, "wb") as stream:
        stream.write(struct.pack("<ii", width, height))
        stream.write(data)
    return width, height


def discover_sources():
    """Return sorted `(stem, path)` pairs for every E2E source image."""
    if not SOURCE_DIR.is_dir():
        raise SystemExit("E2E fixture folder not found: %s" % SOURCE_DIR)
    items = []
    seen = {}
    for path in sorted(SOURCE_DIR.iterdir(), key=lambda item: item.name):
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        stem = path.stem
        if stem in seen:
            raise SystemExit(
                "duplicate E2E fixture stem %r: %s and %s"
                % (stem, seen[stem].name, path.name))
        seen[stem] = path
        items.append((stem, path))
    if not items:
        raise SystemExit("no E2E source images found in %s" % SOURCE_DIR)
    return items


def prepare(fixture_dir=None):
    """(Re)build the fixture set in `fixture_dir` and return its manifest."""
    _import_imaging()
    from PIL import Image

    fixture_dir = Path(fixture_dir or default_fixture_dir())
    if fixture_dir.exists():
        if not fixture_dir.is_dir():
            raise SystemExit("fixture path %s is not a directory" % fixture_dir)
        entries = list(fixture_dir.iterdir())
        if entries and not (fixture_dir / "manifest.json").is_file():
            # --fixtures is caller-supplied; never wipe a directory we do not own.
            raise SystemExit(
                "refusing to clear %s: it is not empty and does not look like a "
                "fixture dir (no manifest.json) — point --fixtures at an empty "
                "directory or the previous fixture dir" % fixture_dir)
        shutil.rmtree(fixture_dir)
    fixture_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "schema": "kylinocr-e2e-fixtures/v1",
        "source": str(SOURCE_DIR),
        "items": {},
    }
    for stem, source_path in discover_sources():
        label_path = SOURCE_DIR / (stem + ".txt")
        width, height = _write_rgb(
            fixture_dir / (stem + ".rgb"), Image.open(source_path))
        if label_path.is_file():
            shutil.copyfile(label_path, fixture_dir / (stem + ".txt"))
        manifest["items"][stem] = {
            "file": stem + ".rgb",
            "width": width,
            "height": height,
            "label": label_path.is_file(),
        }
    with open(fixture_dir / "manifest.json", "w", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, ensure_ascii=False)
    return manifest
