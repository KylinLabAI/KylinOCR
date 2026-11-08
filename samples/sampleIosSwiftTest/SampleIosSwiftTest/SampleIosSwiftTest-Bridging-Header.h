// Bridges the KylinOCR C ABI into the app target. The core is linked
// statically (iOS cannot dlopen a staged dylib), so the symbols are resolved by
// the linker and all cases call them directly.
#ifndef SAMPLE_IOS_SWIFT_TEST_BRIDGING_HEADER_H
#define SAMPLE_IOS_SWIFT_TEST_BRIDGING_HEADER_H

#import "kylin_cls.h"
#import "kylin_det.h"
#import "kylin_rec.h"
#import "kylin_ocr.h"

#endif
