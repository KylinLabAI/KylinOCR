#!/usr/bin/env python3
"""Generate per-descriptor OCR hypothesis text over an approved dataset.

Mirrors test/runners/release_performance.py exactly (same catalog policy,
engine creation, image decoding, staged-lib discovery) so the hypotheses
scored by score_ocr.py describe the same engine runs the report measures.

Usage:
  python3 test/runners/generate_hypotheses.py \
      --dataset-manifest test/core/testfiles/performance/dataset.manifest.json \
      --out "$TMPDIR/KylinOCR/hypotheses"

Writes <out>/<implementation>/<label-base>.<implementation>.txt (one line per
recognized block, pages joined in label page order) for every executable
non-cloud descriptor, ready for:
  score_ocr.py --hypothesis-dir <dir> --hypothesis-suffix .<implementation>.txt

Environment: KYLIN_OCR_MODEL_DIR (model root for the facade's localAi
descriptors) follows the release-report contract. The native core is resolved
from the app-owned stage or installed package by the wrapper; no module-location
variable is read. On Windows the runner preloads the same pinned ORT DLL from
that app-owned bundle before the facade is imported, so a system ORT cannot win
the loader race; a missing DLL is a named error.
"""
import argparse
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SDK_ROOT = HERE.parents[1]


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "kylinocr_release_performance", HERE / "release_performance.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path,
                        help="work folder for hypotheses/<implementation>/")
    parser.add_argument("--allow-cloud", action="store_true",
                        help="also generate cloud descriptor hypotheses")
    args = parser.parse_args(argv)

    rp = _load_runner()
    try:
        rp.preload_ort_runtime()
    except rp.ReportError as exc:
        raise SystemExit(f"pinned ORT preload failed: {exc}") from exc
    if str(SDK_ROOT / "wrappers" / "python") not in sys.path:
        sys.path.insert(0, str(SDK_ROOT / "wrappers" / "python"))
    from kylin_ocr import set_lib_dir  # noqa: PLC0415 - wrapper after sys.path setup
    staged = rp._staged_lib_dir()
    chosen = staged if rp._facade_lib_present(staged) else rp._installed_wrapper_lib_dir()
    if chosen is not None:
        set_lib_dir(str(chosen))

    # The same fail-closed approved-dataset gate release_performance uses.
    intake = rp._module("kylinocr_dataset_intake", HERE / "dataset_intake.py")
    try:
        dataset = intake.load_dataset(args.dataset_manifest, require_approved=True)
    except intake.DatasetError as exc:
        raise SystemExit(f"dataset manifest rejected: {exc}") from exc
    descriptors = rp.load_catalog()
    loader = rp.default_image_loader
    failures: list[str] = []
    for descriptor in descriptors:
        policy, skip = rp.descriptor_policy(descriptor, allow_cloud=args.allow_cloud,
                                            allow_devices=False)
        if policy is None:
            print(f"SKIP {descriptor['id']}: {skip}", file=sys.stderr)
            continue
        slug = descriptor["implementation"]
        out_dir = args.out / "hypotheses" / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        engine = None
        count = 0
        ok = False
        try:
            engine = rp.default_engine_factory(descriptor, policy)
            for label in dataset.approved_labels():
                sidecar = label.label_file
                base = (sidecar[:-len(".label.json")]
                        if sidecar.endswith(".label.json") else Path(sidecar).stem)
                lines = []
                for page_name in label.page_images:
                    rgb, width, height = loader(dataset.root / page_name)
                    blocks, _ = engine.recognize(rgb, width, height)
                    for block in blocks:
                        text = getattr(block, "text", "")
                        if text:
                            lines.append(text)
                (out_dir / f"{base}.{slug}.txt").write_text(
                    "\n".join(lines), encoding="utf-8")
                count += 1
            ok = True
        except Exception as exc:  # noqa: BLE001 - record and continue
            failures.append(f"{descriptor['id']}: {type(exc).__name__}: {exc}")
            print(f"FAIL {descriptor['id']}: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
        finally:
            if engine is not None:
                engine.close()
        if not ok:
            # A failed descriptor leaves a partial hypothesis set; remove it so
            # a partial directory can never be mistaken for a complete one.
            shutil.rmtree(out_dir, ignore_errors=True)
        else:
            print(f"OK {descriptor['id']}: {count} hypothesis file(s) -> {out_dir}",
                  file=sys.stderr)
    if failures:
        print(f"{len(failures)} descriptor(s) failed; hypothesis set is "
              f"incomplete — do not score a partial set as complete",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
