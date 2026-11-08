//! Raw FFI declarations and the runtime library loader for KylinOCR.
//!
//! This crate deliberately owns no logic beyond the C ABI boundary: the POD
//! layouts, the 17 function signatures and the platform loader. The safe
//! wrapper lives in `kylin-ocr`.
//!
//! Desktop consumers load the published per-platform core at run time; the
//! four module libraries are resolved from a caller-supplied directory so the
//! binding itself stays a platform-independent source crate.

#![allow(non_snake_case)]

use std::ffi::{c_char, c_void, CString};
use std::fmt;
use std::path::{Path, PathBuf};

/// `KylinTextBox` (kylin_det.h): four clockwise corners + confidence.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct KylinTextBox {
    pub x: [f32; 4],
    pub y: [f32; 4],
    pub score: f32,
}

/// `KylinOcrResult` (kylin_ocr.h): box[8], text_len, text[1024], confidence.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct KylinOcrResult {
    pub box_: [f32; 8],
    pub text_len: i32,
    pub text: [u8; 1024],
    pub confidence: f32,
}

impl Default for KylinOcrResult {
    fn default() -> Self {
        Self {
            box_: [0.0; 8],
            text_len: 0,
            text: [0u8; 1024],
            confidence: 0.0,
        }
    }
}

/// Documented per-result UTF-8 cap (NUL is only a convenience terminator).
pub const OCR_TEXT_CAPACITY: usize = 1024;

/// A loader / symbol error.
#[derive(Debug, Clone)]
pub struct LoadError {
    pub message: String,
}

impl LoadError {
    fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
        }
    }
}

impl fmt::Display for LoadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.message)
    }
}

impl std::error::Error for LoadError {}

/// An open module library. Symbols stay valid while this handle is alive.
pub struct DynLib {
    handle: *mut c_void,
    path: PathBuf,
}

impl DynLib {
    pub fn open(path: impl AsRef<Path>) -> Result<Self, LoadError> {
        let path = path.as_ref().to_path_buf();
        let c_path = to_cstring(&path)?;
        let handle = unsafe { imp::open(c_path.as_ptr()) };
        if handle.is_null() {
            return Err(LoadError::new(format!(
                "cannot load library {}",
                path.display()
            )));
        }
        Ok(Self { handle, path })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Resolve one symbol and reinterpret it as a typed function pointer.
    ///
    /// # Safety
    /// `T` must be the exact C signature of `name`.
    pub unsafe fn symbol<T: Copy>(&self, name: &str) -> Result<T, LoadError> {
        let c_name = CString::new(name)
            .map_err(|_| LoadError::new(format!("symbol name contains NUL: {name}")))?;
        let raw = imp::sym(self.handle, c_name.as_ptr());
        if raw.is_null() {
            return Err(LoadError::new(format!(
                "{} does not export {}",
                self.path.display(),
                name
            )));
        }
        Ok(std::mem::transmute_copy::<*mut c_void, T>(&raw))
    }
}

impl Drop for DynLib {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            unsafe { imp::close(self.handle) };
            self.handle = std::ptr::null_mut();
        }
    }
}

// ------------------------------------------------------------- module APIs

macro_rules! api_struct {
    ($name:ident { $($field:ident : $ty:ty),* $(,)? }) => {
        #[derive(Clone, Copy)]
        pub struct $name {
            $(pub $field: $ty,)*
        }
    };
}

api_struct!(ClsApi {
    create: unsafe extern "C" fn(*const c_char) -> *mut c_void,
    classify: unsafe extern "C" fn(*mut c_void, *const u8, i32, i32) -> i32,
    destroy: unsafe extern "C" fn(*mut c_void),
    last_error: unsafe extern "C" fn() -> *const c_char,
});

api_struct!(DetApi {
    create: unsafe extern "C" fn(*const c_char) -> *mut c_void,
    detect: unsafe extern "C" fn(*mut c_void, *const u8, i32, i32, *mut KylinTextBox, i32, *mut i32) -> i32,
    destroy: unsafe extern "C" fn(*mut c_void),
    last_error: unsafe extern "C" fn() -> *const c_char,
});

api_struct!(RecApi {
    create: unsafe extern "C" fn(*const c_char, *const c_char) -> *mut c_void,
    recognize: unsafe extern "C" fn(*mut c_void, *const u8, i32, i32, *mut c_char, i32, *mut f32) -> i32,
    destroy: unsafe extern "C" fn(*mut c_void),
    last_error: unsafe extern "C" fn() -> *const c_char,
});

api_struct!(OcrApi {
    create: unsafe extern "C" fn(*const c_char, *const c_char, *const c_char) -> *mut c_void,
    recognize: unsafe extern "C" fn(*mut c_void, *const u8, i32, i32, *mut KylinOcrResult, i32, *mut i32) -> i32,
    destroy: unsafe extern "C" fn(*mut c_void),
    rotate180: unsafe extern "C" fn(*const u8, i32, i32, *mut u8),
    last_error: unsafe extern "C" fn() -> *const c_char,
});

impl ClsApi {
    pub fn load(lib: &DynLib) -> Result<Self, LoadError> {
        unsafe {
            Ok(Self {
                create: lib.symbol("kylin_cls_create")?,
                classify: lib.symbol("kylin_cls_classify")?,
                destroy: lib.symbol("kylin_cls_destroy")?,
                last_error: lib.symbol("kylin_cls_last_error_message")?,
            })
        }
    }
}

impl DetApi {
    pub fn load(lib: &DynLib) -> Result<Self, LoadError> {
        unsafe {
            Ok(Self {
                create: lib.symbol("kylin_det_create")?,
                detect: lib.symbol("kylin_det_detect")?,
                destroy: lib.symbol("kylin_det_destroy")?,
                last_error: lib.symbol("kylin_det_last_error_message")?,
            })
        }
    }
}

impl RecApi {
    pub fn load(lib: &DynLib) -> Result<Self, LoadError> {
        unsafe {
            Ok(Self {
                create: lib.symbol("kylin_rec_create")?,
                recognize: lib.symbol("kylin_rec_recognize")?,
                destroy: lib.symbol("kylin_rec_destroy")?,
                last_error: lib.symbol("kylin_rec_last_error_message")?,
            })
        }
    }
}

impl OcrApi {
    pub fn load(lib: &DynLib) -> Result<Self, LoadError> {
        unsafe {
            Ok(Self {
                create: lib.symbol("kylin_ocr_create")?,
                recognize: lib.symbol("kylin_ocr_recognize")?,
                destroy: lib.symbol("kylin_ocr_destroy")?,
                rotate180: lib.symbol("kylin_image_rotate180")?,
                last_error: lib.symbol("kylin_ocr_last_error_message")?,
            })
        }
    }
}

// ------------------------------------------------------------------ helpers

/// Per-platform module file names, in the same order as the C ABI modules.
pub fn library_candidates(module: &str) -> Vec<String> {
    if cfg!(windows) {
        vec![format!("{module}.dll"), format!("lib{module}.dll")]
    } else if cfg!(target_os = "macos") {
        vec![format!("lib{module}.dylib"), format!("{module}.dylib")]
    } else {
        vec![format!("lib{module}.so"), format!("{module}.so")]
    }
}

/// Resolve a module library inside `dir`, preferring the platform's canonical
/// name and falling back to the common alternatives.
pub fn resolve_library(dir: impl AsRef<Path>, module: &str) -> PathBuf {
    let dir = dir.as_ref();
    let candidates = library_candidates(module);
    for name in &candidates {
        let path = dir.join(name);
        if path.is_file() {
            return path;
        }
    }
    dir.join(&candidates[0])
}

fn to_cstring(path: &Path) -> Result<CString, LoadError> {
    let text = path.to_string_lossy().into_owned();
    CString::new(text.into_bytes())
        .map_err(|_| LoadError::new(format!("path contains NUL: {}", path.display())))
}

// ------------------------------------------------------------ WINDOWS loader

#[cfg(windows)]
mod imp {
    use std::ffi::{c_char, c_void};

    extern "system" {
        fn LoadLibraryA(name: *const c_char) -> *mut c_void;
        fn GetProcAddress(module: *mut c_void, name: *const c_char) -> *mut c_void;
        fn FreeLibrary(module: *mut c_void) -> i32;
    }

    pub unsafe fn open(path: *const c_char) -> *mut c_void {
        LoadLibraryA(path)
    }

    pub unsafe fn sym(module: *mut c_void, name: *const c_char) -> *mut c_void {
        GetProcAddress(module, name)
    }

    pub unsafe fn close(module: *mut c_void) {
        FreeLibrary(module);
    }
}

// --------------------------------------------------------------- UNIX loader

#[cfg(unix)]
mod imp {
    use std::ffi::{c_char, c_int, c_void};

    #[cfg_attr(target_os = "linux", link(name = "dl"))]
    extern "C" {
        fn dlopen(path: *const c_char, flags: c_int) -> *mut c_void;
        fn dlsym(handle: *mut c_void, name: *const c_char) -> *mut c_void;
        fn dlclose(handle: *mut c_void) -> c_int;
    }

    const RTLD_NOW: c_int = 2;

    pub unsafe fn open(path: *const c_char) -> *mut c_void {
        dlopen(path, RTLD_NOW)
    }

    pub unsafe fn sym(handle: *mut c_void, name: *const c_char) -> *mut c_void {
        dlsym(handle, name)
    }

    pub unsafe fn close(handle: *mut c_void) {
        dlclose(handle);
    }
}

// ---------------------------------------------- Windows DLL-directory helper

#[cfg(windows)]
pub fn add_dll_directory(dir: impl AsRef<Path>) -> Result<(), LoadError> {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;
    use std::sync::Once;

    extern "system" {
        fn SetDefaultDllDirectories(flags: u32) -> i32;
        fn AddDllDirectory(path: *const u16) -> *mut c_void;
    }

    const LOAD_LIBRARY_SEARCH_DEFAULT_DIRS: u32 = 0x0000_1000;
    static INIT: Once = Once::new();
    INIT.call_once(|| {
        // User directories must be consulted BEFORE System32: Windows 11 ships
        // its own onnxruntime.dll (Windows ML, ORT 1.17) there and the core is
        // built against 1.28.
        unsafe { SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS) };
    });

    let dir = dir.as_ref();
    let wide: Vec<u16> = dir
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let cookie = unsafe { AddDllDirectory(wide.as_ptr()) };
    if cookie.is_null() {
        return Err(LoadError::new(format!(
            "AddDllDirectory({}) failed",
            dir.display()
        )));
    }
    Ok(())
}

#[cfg(not(windows))]
pub fn add_dll_directory(_dir: impl AsRef<Path>) -> Result<(), LoadError> {
    Ok(())
}
