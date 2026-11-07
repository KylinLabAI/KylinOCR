"""Fixture preparation for the cross-language E2E contract (plan §4.2).

Fixtures are DERIVED into the system temp folder from `test/core/testfiles/`;
nothing derived is committed. Every language sample reads the same directory and
the same format, so the byte stream — not the language — is the variable:

    int32 width | int32 height | RGB HWC uint8 (width * height * 3)

`<name>.txt` sits next to `<name>.rgb` when a ground-truth label exists, so the
sample can score itself exactly like `test/core/run_test.py`.
"""

import json
import shutil
import struct
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "test" / "core" / "testfiles"

# name -> (source image, label or None, transform)
UPRIGHT_SOURCE = "tijian_na_1_CW0.png"
DET_SOURCE = "bingli_zy_1_CW0.jpeg"
# A fully printed page stored in the repo at 180°. Rotated back it gives C02 a
# real upright page, and the file as-is is C03's `_CW180` fixture.
PAGE_SOURCE = "bingli_mz_2_CW180.png"
# Printed radiology report: plain reading-order text, so C06's Levenshtein
# metric (which is order-sensitive) stays above the 0.85 threshold.
MRI_SOURCE = "jiancha_MRI_CW0.jpg"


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


def _rotate_180(image):
    """Exact 180° transpose — no resampling, so the test reference stays exact."""
    Image = _import_imaging()
    return image.transpose(Image.Transpose.ROTATE_180)


def _select_single_line(image):
    """Crop one text line out of a multi-line document.

    Row ink profile → the densest contiguous ink run → trim horizontal margins.
    Deterministic for a given source image, so C05's golden text is stable.

    rec resizes a crop to 48 px tall, so a line much wider than its height
    loses crispness on the way in. Prefer the candidate closest to a compact
    line (≤ 6.7× its height); only fall back to the densest run when none fits.
    """
    try:
        import numpy as np
    except ImportError as error:  # pragma: no cover - host dependency
        raise SystemExit("e2e fixtures need numpy (pip install numpy): %s" % error)
    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    height, width = gray.shape
    ink = (gray < 160).sum(axis=1)
    threshold = max(3, int(width * 0.02))
    runs = []
    start = None
    for y, value in enumerate(ink):
        if value >= threshold and start is None:
            start = y
        elif value < threshold and start is not None:
            runs.append((start, y))
            start = None
    if start is not None:
        runs.append((start, height))
    # A single text line, not a paragraph block or a page border.
    candidates = [run for run in runs if 8 <= run[1] - run[0] <= 80]
    if not candidates:
        raise SystemExit("no text line found in the det fixture")

    padding = 6
    max_aspect = 320.0 / 48.0
    best = None
    for run in candidates:
        top = max(0, run[0] - padding)
        bottom = min(height, run[1] + padding)
        columns = (gray[top:bottom] < 160).sum(axis=0)
        columns_present = np.nonzero(columns >= 1)[0]
        left = max(0, int(columns_present[0]) - 10)
        right = min(width, int(columns_present[-1]) + 10)
        line_width = right - left
        line_height = bottom - top
        aspect = line_width / float(line_height)
        ink_total = int(ink[run[0]:run[1]].sum())
        key = (aspect <= max_aspect, ink_total)
        if best is None or key > best[0]:
            best = (key, (left, top, right, bottom))
    return image.crop(best[1])


def prepare(fixture_dir=None):
    """(Re)build the fixture set in `fixture_dir` and return its manifest."""
    Image = _import_imaging()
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

    upright_source = Image.open(SOURCE_DIR / UPRIGHT_SOURCE)
    det_source = Image.open(SOURCE_DIR / DET_SOURCE)
    page_source = Image.open(SOURCE_DIR / PAGE_SOURCE)
    mri_source = Image.open(SOURCE_DIR / MRI_SOURCE)
    manifest = {
        "schema": "kylinocr-e2e-fixtures/v1",
        "source": str(SOURCE_DIR),
        "items": {},
    }

    def emit(name, image, label_stem=None):
        width, height = _write_rgb(fixture_dir / (name + ".rgb"), image)
        if label_stem:
            label = SOURCE_DIR / (label_stem + ".txt")
            if label.is_file():
                shutil.copyfile(label, fixture_dir / (name + ".txt"))
        manifest["items"][name] = {
            "file": name + ".rgb",
            "width": width,
            "height": height,
            "label": bool(label_stem and (SOURCE_DIR / (label_stem + ".txt")).is_file()),
        }

    line = _select_single_line(det_source)
    emit("upright", upright_source, "tijian_na_1_CW0")
    emit("line", line, "bingli_zy_1_CW0")
    # Full pages. `page` is printed and stored at 180°; rotated back it is the
    # upright page for C02/C06/C11. `page_cw180` is the raw file (C03).
    emit("page", _rotate_180(page_source), "bingli_mz_2_CW180")
    emit("page_cw180", page_source)
    emit("det", det_source, "bingli_zy_1_CW0")
    # C06 needs three printed pages whose block order matches the label order.
    emit("mri", mri_source, "jiancha_MRI_CW0")
    with open(fixture_dir / "manifest.json", "w", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, ensure_ascii=False)
    return manifest
