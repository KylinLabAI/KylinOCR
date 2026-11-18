//! Safe Rust binding for the KylinOCR C ABI.
//!
//! Mirrors `wrappers/python` and `wrappers/go`: every engine is a thin handle
//! around one `kylin_*` module and the OCR itself stays in the native core.
//! There is no rotation, no decoding and no text-length logic in this crate —
//! `Library::rotate180` calls the core's `kylin_image_rotate180`, and the
//! `text_len` written by the core is the only source of truth for truncation.
//!
//! Desktop consumers load the published per-platform core at run time:
//!
//! ```no_run
//! use kylin_ocr::Library;
//!
//! let library = Library::load("build/windows-x64/release/stage/lib")?;
//! let ocr = library.open_ocr("det.onnx", "rec.onnx", "keys.txt")?;
//! let blocks = ocr.recognize(&rgb, width, height, 256)?;
//! # Ok::<(), kylin_ocr::Error>(())
//! ```

pub mod facade;

use std::ffi::{c_char, c_void, CStr, CString};
use std::fmt;
use std::path::{Path, PathBuf};

pub use kylin_ocr_sys::{KylinTextBox, LoadError, OCR_TEXT_CAPACITY};
use kylin_ocr_sys::{ClsApi, DetApi, DynLib, KylinOcrResult, OcrApi, RecApi};

/// One OCR result line: the eight box coordinates plus the decoded UTF-8 text.
#[derive(Debug, Clone)]
pub struct Block {
    pub box_: [f32; 8],
    pub text: String,
    pub confidence: f32,
}

/// A binding failure (bad buffer, refused model, core-reported error).
#[derive(Debug, Clone)]
pub struct Error {
    pub message: String,
}

impl Error {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "{}", self.message)
    }
}

impl std::error::Error for Error {}

impl From<LoadError> for Error {
    fn from(error: LoadError) -> Self {
        Self::new(error.message)
    }
}

/// The four resolved module libraries plus their C ABI entry points.
///
/// The handles stay open for the whole lifetime of this value, so every engine
/// borrowed from it is valid only while the `Library` is alive.
pub struct Library {
    cls: ClsApi,
    det: DetApi,
    rec: RecApi,
    ocr: OcrApi,
    _libs: Vec<DynLib>,
}

// The module handles are reference-counted OS loader handles with no mutable
// Rust state. Engines are created and used per thread; the C ABI itself is
// documented as safe for concurrent engine use (C10/C17 rely on that).
unsafe impl Send for Library {}
unsafe impl Sync for Library {}

impl Library {
    /// Resolve and open the four module libraries from `dir`.
    ///
    /// On Windows the directories that actually hold `onnxruntime.dll` are
    /// registered first: Windows 11 ships its own ONNX Runtime (Windows ML,
    /// API 17) in System32 and the core targets 1.28, so letting the loader
    /// prefer System32 would make every engine creation fail.
    pub fn load(dir: impl AsRef<Path>) -> Result<Self, Error> {
        let dir = dir.as_ref();
        register_loader_dirs(dir);
        let cls_lib = DynLib::open(kylin_ocr_sys::resolve_library(dir, "kylin_cls"))?;
        let det_lib = DynLib::open(kylin_ocr_sys::resolve_library(dir, "kylin_det"))?;
        let rec_lib = DynLib::open(kylin_ocr_sys::resolve_library(dir, "kylin_rec"))?;
        let ocr_lib = DynLib::open(kylin_ocr_sys::resolve_library(dir, "kylin_ocr"))?;
        let cls = ClsApi::load(&cls_lib)?;
        let det = DetApi::load(&det_lib)?;
        let rec = RecApi::load(&rec_lib)?;
        let ocr = OcrApi::load(&ocr_lib)?;
        Ok(Self {
            cls,
            det,
            rec,
            ocr,
            _libs: vec![cls_lib, det_lib, rec_lib, ocr_lib],
        })
    }

    /// Number of module libraries this binding resolves (the C01 contract).
    pub const LIBRARY_COUNT: usize = 4;

    /// Number of C ABI symbols this binding resolves (the C01 contract).
    pub const SYMBOL_COUNT: usize = 17;

    pub fn open_cls(&self, model: impl AsRef<Path>) -> Result<Cls<'_>, Error> {
        Cls::new(self, model)
    }

    pub fn open_det(&self, model: impl AsRef<Path>) -> Result<Det<'_>, Error> {
        Det::new(self, model)
    }

    pub fn open_rec(&self, model: impl AsRef<Path>, dict: impl AsRef<Path>) -> Result<Rec<'_>, Error> {
        Rec::new(self, model, dict)
    }

    pub fn open_ocr(
        &self,
        det: impl AsRef<Path>,
        rec: impl AsRef<Path>,
        dict: impl AsRef<Path>,
    ) -> Result<Ocr<'_>, Error> {
        Ocr::new(self, det, rec, dict)
    }

    /// Rotate an RGB HWC buffer by 180 degrees using the core's implementation.
    pub fn rotate180(&self, rgb: &[u8], width: i32, height: i32) -> Result<Vec<u8>, Error> {
        expect_rgb(rgb, width, height)?;
        let mut out = vec![0u8; rgb.len()];
        unsafe { (self.ocr.rotate180)(rgb.as_ptr(), width, height, out.as_mut_ptr()) };
        Ok(out)
    }

    pub fn last_cls_error(&self) -> String {
        read_last_error(self.cls.last_error)
    }

    pub fn last_det_error(&self) -> String {
        read_last_error(self.det.last_error)
    }

    pub fn last_rec_error(&self) -> String {
        read_last_error(self.rec.last_error)
    }

    pub fn last_ocr_error(&self) -> String {
        read_last_error(self.ocr.last_error)
    }
}

/// Direction classifier (`kylin_cls_*`).
pub struct Cls<'a> {
    library: &'a Library,
    handle: *mut c_void,
}

impl<'a> Cls<'a> {
    fn new(library: &'a Library, model: impl AsRef<Path>) -> Result<Self, Error> {
        let model = path_cstring(model.as_ref())?;
        let handle = unsafe { (library.cls.create)(model.as_ptr()) };
        if handle.is_null() {
            return Err(Error::new(format!(
                "kylin_cls_create failed: {}",
                library.last_cls_error()
            )));
        }
        Ok(Self { library, handle })
    }

    /// `0` = upright, `1` = upside-down. A core error is an `Err`, never `-1`.
    pub fn classify(&self, rgb: &[u8], width: i32, height: i32) -> Result<i32, Error> {
        expect_rgb(rgb, width, height)?;
        let rc = unsafe {
            (self.library.cls.classify)(self.handle, rgb.as_ptr(), width, height)
        };
        if rc < 0 {
            return Err(Error::new(format!(
                "kylin_cls_classify failed: {}",
                self.library.last_cls_error()
            )));
        }
        Ok(rc)
    }

    pub fn last_error(&self) -> String {
        self.library.last_cls_error()
    }
}

impl Drop for Cls<'_> {
    fn drop(&mut self) {
        unsafe { (self.library.cls.destroy)(self.handle) };
    }
}

/// Text detector (`kylin_det_*`).
pub struct Det<'a> {
    library: &'a Library,
    handle: *mut c_void,
}

impl<'a> Det<'a> {
    fn new(library: &'a Library, model: impl AsRef<Path>) -> Result<Self, Error> {
        let model = path_cstring(model.as_ref())?;
        let handle = unsafe { (library.det.create)(model.as_ptr()) };
        if handle.is_null() {
            return Err(Error::new(format!(
                "kylin_det_create failed: {}",
                library.last_det_error()
            )));
        }
        Ok(Self { library, handle })
    }

    pub fn detect(&self, rgb: &[u8], width: i32, height: i32, max_boxes: usize) -> Result<Vec<KylinTextBox>, Error> {
        expect_rgb(rgb, width, height)?;
        let capacity = expect_capacity(max_boxes, "max_boxes")?;
        let mut out = vec![KylinTextBox::default(); capacity];
        let mut count: i32 = 0;
        let rc = unsafe {
            (self.library.det.detect)(
                self.handle,
                rgb.as_ptr(),
                width,
                height,
                out.as_mut_ptr(),
                capacity as i32,
                &mut count,
            )
        };
        if rc != 0 {
            return Err(Error::new(format!(
                "kylin_det_detect failed: {}",
                self.library.last_det_error()
            )));
        }
        out.truncate(clamp_count(count, capacity));
        Ok(out)
    }

    pub fn last_error(&self) -> String {
        self.library.last_det_error()
    }
}

impl Drop for Det<'_> {
    fn drop(&mut self) {
        unsafe { (self.library.det.destroy)(self.handle) };
    }
}

/// Single-line recognizer (`kylin_rec_*`).
pub struct Rec<'a> {
    library: &'a Library,
    handle: *mut c_void,
}

impl<'a> Rec<'a> {
    fn new(library: &'a Library, model: impl AsRef<Path>, dict: impl AsRef<Path>) -> Result<Self, Error> {
        let model = path_cstring(model.as_ref())?;
        let dict = path_cstring(dict.as_ref())?;
        let handle = unsafe { (library.rec.create)(model.as_ptr(), dict.as_ptr()) };
        if handle.is_null() {
            return Err(Error::new(format!(
                "kylin_rec_create failed: {}",
                library.last_rec_error()
            )));
        }
        Ok(Self { library, handle })
    }

    pub fn recognize(&self, rgb: &[u8], width: i32, height: i32) -> Result<(String, f32), Error> {
        self.recognize_with_capacity(rgb, width, height, OCR_TEXT_CAPACITY)
    }

    /// `out_size` exercises the C ABI's documented truncation contract (C11).
    pub fn recognize_with_capacity(
        &self,
        rgb: &[u8],
        width: i32,
        height: i32,
        out_size: usize,
    ) -> Result<(String, f32), Error> {
        expect_rgb(rgb, width, height)?;
        let capacity = expect_capacity(out_size, "out_size")?;
        let mut text = vec![0u8; capacity];
        let mut confidence: f32 = 0.0;
        let rc = unsafe {
            (self.library.rec.recognize)(
                self.handle,
                rgb.as_ptr(),
                width,
                height,
                text.as_mut_ptr() as *mut c_char,
                capacity as i32,
                &mut confidence,
            )
        };
        if rc != 0 {
            return Err(Error::new(format!(
                "kylin_rec_recognize failed: {}",
                self.library.last_rec_error()
            )));
        }
        let end = text.iter().position(|byte| *byte == 0).unwrap_or(text.len());
        Ok((String::from_utf8_lossy(&text[..end]).into_owned(), confidence))
    }

    pub fn last_error(&self) -> String {
        self.library.last_rec_error()
    }
}

impl Drop for Rec<'_> {
    fn drop(&mut self) {
        unsafe { (self.library.rec.destroy)(self.handle) };
    }
}

/// Combined det+rec engine (`kylin_ocr_*`).
pub struct Ocr<'a> {
    library: &'a Library,
    handle: *mut c_void,
}

impl<'a> Ocr<'a> {
    fn new(
        library: &'a Library,
        det: impl AsRef<Path>,
        rec: impl AsRef<Path>,
        dict: impl AsRef<Path>,
    ) -> Result<Self, Error> {
        let det = path_cstring(det.as_ref())?;
        let rec = path_cstring(rec.as_ref())?;
        let dict = path_cstring(dict.as_ref())?;
        let handle = unsafe { (library.ocr.create)(det.as_ptr(), rec.as_ptr(), dict.as_ptr()) };
        if handle.is_null() {
            return Err(Error::new(format!(
                "kylin_ocr_create failed: {}",
                library.last_ocr_error()
            )));
        }
        Ok(Self { library, handle })
    }

    pub fn recognize(
        &self,
        rgb: &[u8],
        width: i32,
        height: i32,
        max_results: usize,
    ) -> Result<Vec<Block>, Error> {
        expect_rgb(rgb, width, height)?;
        let capacity = expect_capacity(max_results, "max_results")?;
        let mut out = vec![KylinOcrResult::default(); capacity];
        let mut count: i32 = 0;
        let rc = unsafe {
            (self.library.ocr.recognize)(
                self.handle,
                rgb.as_ptr(),
                width,
                height,
                out.as_mut_ptr(),
                capacity as i32,
                &mut count,
            )
        };
        if rc != 0 {
            return Err(Error::new(format!(
                "kylin_ocr_recognize failed: {}",
                self.library.last_ocr_error()
            )));
        }
        let count = clamp_count(count, capacity);
        let mut blocks = Vec::with_capacity(count);
        for result in &out[..count] {
            // `text_len` is authoritative: the core may truncate a long line and
            // the buffer is not guaranteed to be NUL-terminated at that point.
            let len = result.text_len.clamp(0, OCR_TEXT_CAPACITY as i32) as usize;
            blocks.push(Block {
                box_: result.box_,
                text: String::from_utf8_lossy(&result.text[..len]).into_owned(),
                confidence: result.confidence,
            });
        }
        Ok(blocks)
    }

    pub fn last_error(&self) -> String {
        self.library.last_ocr_error()
    }
}

impl Drop for Ocr<'_> {
    fn drop(&mut self) {
        unsafe { (self.library.ocr.destroy)(self.handle) };
    }
}

// ------------------------------------------------------------------ helpers

fn read_last_error(get: unsafe extern "C" fn() -> *const c_char) -> String {
    let pointer = unsafe { get() };
    if pointer.is_null() {
        return String::new();
    }
    unsafe { CStr::from_ptr(pointer) }
        .to_string_lossy()
        .into_owned()
}

fn path_cstring(path: &Path) -> Result<CString, Error> {
    let text = path.to_string_lossy();
    CString::new(text.as_bytes())
        .map_err(|_| Error::new(format!("path contains NUL: {}", path.display())))
}

fn expect_rgb(rgb: &[u8], width: i32, height: i32) -> Result<(), Error> {
    if width <= 0 || height <= 0 {
        return Err(Error::new(format!(
            "width and height must be positive (got {width}x{height})"
        )));
    }
    let expected = (width as usize) * (height as usize) * 3;
    if rgb.len() != expected {
        return Err(Error::new(format!(
            "rgb buffer must be exactly {expected} bytes (width*height*3), got {}",
            rgb.len()
        )));
    }
    Ok(())
}

fn expect_capacity(capacity: usize, name: &str) -> Result<usize, Error> {
    if capacity == 0 {
        return Err(Error::new(format!("{name} must be at least 1")));
    }
    Ok(capacity)
}

fn clamp_count(count: i32, capacity: usize) -> usize {
    count.clamp(0, capacity as i32) as usize
}

/// Register the directories that carry `onnxruntime.dll` with the Windows loader.
///
/// This is the same fix the Python / Go / Node samples carry: `PATH` alone ranks
/// below System32, and System32's ONNX Runtime is a different API version.
fn register_loader_dirs(lib_dir: &Path) {
    #[cfg(windows)]
    {
        let mut seen: Vec<String> = Vec::new();
        let mut candidates: Vec<PathBuf> = vec![lib_dir.to_path_buf()];
        if let Some(path) = std::env::var_os("PATH") {
            candidates.extend(std::env::split_paths(&path));
        }
        for entry in candidates {
            if entry.as_os_str().is_empty() {
                continue;
            }
            let key = entry.to_string_lossy().to_lowercase();
            if seen.contains(&key) {
                continue;
            }
            let system_dir = key.ends_with("\\windows\\system32")
                || key.ends_with("\\windows\\syswow64");
            seen.push(key);
            if system_dir || !entry.join("onnxruntime.dll").is_file() {
                continue;
            }
            let _ = kylin_ocr_sys::add_dll_directory(&entry);
        }
    }
    #[cfg(not(windows))]
    {
        let _ = lib_dir;
    }
}
