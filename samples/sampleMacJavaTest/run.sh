#!/bin/sh
# sampleMacJavaTest runner — compiles the wrapper + this sample to a temp
# directory (nothing is written into the repo tree) and runs it.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CLASSES="${TMPDIR:-/tmp}/KylinOCR/p1-java/classes"
mkdir -p "$CLASSES"
javac --release 22 -d "$CLASSES" \
    "$HERE/../../wrappers/java/src/main/java/tech/kylinlab/kylin/ocr/KylinOcr.java" \
    "$HERE/SampleMacJavaTest.java"
exec java -cp "$CLASSES" SampleMacJavaTest "$@"
