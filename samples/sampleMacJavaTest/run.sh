#!/bin/sh
# sampleMacJavaTest runner — compiles the wrapper + this sample to a temp
# directory (nothing is written into the repo tree) and runs it.
#
# KYLIN_ORT_LIBDIR (set by `build.py test`) names the ONNX Runtime directory the
# sample is meant to bind; it is preloaded by absolute path so a same-named
# runtime earlier in the loader search cannot answer the core's API request.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CLASSES="${TMPDIR:-/tmp}/KylinOCR/p1-java/classes"
mkdir -p "$CLASSES"
javac --release 22 -d "$CLASSES" \
    "$HERE/../../wrappers/java/src/main/java/tech/kylinlab/kylin/ocr/KylinOcr.java" \
    "$HERE/SampleMacJavaTest.java"
PRELOAD=""
if [ -n "${KYLIN_ORT_LIBDIR:-}" ]; then
    for name in libonnxruntime.dylib libonnxruntime.so onnxruntime.dll; do
        if [ -f "$KYLIN_ORT_LIBDIR/$name" ]; then
            PRELOAD="-Dkylin.ocr.runtime.lib=$KYLIN_ORT_LIBDIR/$name"
            break
        fi
    done
fi
exec java "-XX:ErrorFile=$CLASSES/hs_err_pid%p.log" ${PRELOAD:+"$PRELOAD"} -cp "$CLASSES" SampleMacJavaTest "$@"
