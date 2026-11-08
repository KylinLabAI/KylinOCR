//! Build glue for the optional iOS/static-core path.
//!
//! Desktop consumers load the published per-platform core at run time (see
//! `DynLib`), so no native library is needed at build time. On iOS the core
//! ships as static libraries; set `KYLINOCR_STATIC_LIB_DIR` to the directory
//! that holds `libkylin_{ocr,det,rec,cls}.a` and this build script emits the
//! matching link directives for the final app.
fn main() {
    println!("cargo:rerun-if-env-changed=KYLINOCR_STATIC_LIB_DIR");
    if let Ok(dir) = std::env::var("KYLINOCR_STATIC_LIB_DIR") {
        if !dir.is_empty() {
            println!("cargo:rustc-link-search=native={dir}");
            for lib in ["kylin_ocr", "kylin_det", "kylin_rec", "kylin_cls"] {
                println!("cargo:rustc-link-lib=static={lib}");
            }
        }
    }
}
