//! Safe Rust binding for the core generic OCR facade.
//! Only marshals C ABI structs and handle lifetimes; no OCR logic here.

use kylin_ocr_sys::{DynLib, LoadError};
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::marker::PhantomData;
use std::path::Path;

pub const OK: i32 = 0;
pub const BUFFER_TOO_SMALL: i32 = 7;
pub const ALLOW_CLOUD: u32 = 1 << 0;
pub const REQUIRE_OFFLINE: u32 = 1 << 1;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Capabilities {
    pub has_bbox: i32,
    pub has_confidence: i32,
    pub has_reading_order: i32,
    pub supports_tables: i32,
    pub supports_pdf: i32,
    pub has_usage: i32,
    pub max_image_bytes: i32,
    pub max_image_side_px: i32,
    pub orientation_modes: u32,
    pub is_offline: i32,
    pub vendor_model_id: [u8; 64],
    pub language_coverage: [u8; 128],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Descriptor {
    pub id: [u8; 96],
    pub kind: [u8; 16],
    pub display_name: [u8; 96],
    pub platforms: u32,
    pub available: i32,
    pub skip_reason: [u8; 256],
    pub payload_bytes: i32,
    pub capabilities: Capabilities,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Policy {
    pub struct_size: u32,
    pub flags: u32,
    pub max_image_bytes: i32,
    pub max_image_side_px: i32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Options {
    pub struct_size: u32,
    pub language_hint: *const c_char,
    pub orientation_hint: i32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Block {
    pub fields: u32,
    pub box_: [f32; 8],
    pub confidence: f32,
    pub reading_order: i32,
    pub text_len: i32,
    pub text: [u8; 1024],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Summary {
    pub struct_size: u32,
    pub fields: u32,
    pub usage_tokens: i64,
}

impl Default for Capabilities {
    fn default() -> Self {
        Self {
            has_bbox: 0, has_confidence: 0, has_reading_order: 0,
            supports_tables: 0, supports_pdf: 0, has_usage: 0,
            max_image_bytes: 0, max_image_side_px: 0, orientation_modes: 0,
            is_offline: 0, vendor_model_id: [0; 64], language_coverage: [0; 128],
        }
    }
}

impl Default for Descriptor {
    fn default() -> Self {
        Self {
            id: [0; 96], kind: [0; 16], display_name: [0; 96], platforms: 0,
            available: 0, skip_reason: [0; 256], payload_bytes: 0,
            capabilities: Capabilities::default(),
        }
    }
}

impl Default for Block {
    fn default() -> Self {
        Self {
            fields: 0, box_: [0.0; 8], confidence: 0.0, reading_order: 0,
            text_len: 0, text: [0; 1024],
        }
    }
}

#[derive(Debug)]
pub struct Error {
    pub code: i32,
    pub message: String,
}
impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} (code {})", self.message, self.code)
    }
}
impl std::error::Error for Error {}

type CatalogCount = unsafe extern "C" fn() -> c_int;
type CatalogDescribe = unsafe extern "C" fn(c_int, *mut Descriptor) -> c_int;
type CatalogFind = unsafe extern "C" fn(*const c_char, *mut Descriptor) -> c_int;
type Create = unsafe extern "C" fn(
    *const c_char,
    *const c_char,
    *const Policy,
    *mut *mut c_void,
) -> c_int;
type Recognize = unsafe extern "C" fn(
    *mut c_void,
    *const u8,
    c_int,
    c_int,
    *const Options,
    *mut Block,
    c_int,
    *mut c_int,
    *mut Summary,
) -> c_int;
type Destroy = unsafe extern "C" fn(*mut c_void);
type LastError = unsafe extern "C" fn() -> *const c_char;

/// Loads `libkylin_ocr_facade` from a staged core directory.
pub struct Facade {
    _lib: DynLib,
    count: CatalogCount,
    describe: CatalogDescribe,
    find: CatalogFind,
    create: Create,
    recognize: Recognize,
    destroy: Destroy,
    last_error: LastError,
}

impl Facade {
    pub fn open(dir: impl AsRef<Path>) -> Result<Self, LoadError> {
        let name = if cfg!(windows) {
            "kylin_ocr_facade.dll"
        } else if cfg!(target_os = "macos") {
            "libkylin_ocr_facade.dylib"
        } else {
            "libkylin_ocr_facade.so"
        };
        let lib = DynLib::open(dir.as_ref().join(name))?;
        unsafe {
            Ok(Self {
                count: lib.symbol("kylin_ocr_catalog_count")?,
                describe: lib.symbol("kylin_ocr_catalog_describe")?,
                find: lib.symbol("kylin_ocr_catalog_find")?,
                create: lib.symbol("kylin_ocr_engine_create")?,
                recognize: lib.symbol("kylin_ocr_engine_recognize")?,
                destroy: lib.symbol("kylin_ocr_engine_destroy")?,
                last_error: lib.symbol("kylin_ocr_engine_last_error_message")?,
                _lib: lib,
            })
        }
    }

    fn error(&self, code: i32) -> Error {
        let message = unsafe {
            let pointer = (self.last_error)();
            if pointer.is_null() {
                String::new()
            } else {
                CStr::from_ptr(pointer).to_string_lossy().into_owned()
            }
        };
        Error { code, message }
    }

    pub fn catalog(&self) -> Result<Vec<Descriptor>, Error> {
        let mut result = Vec::new();
        for index in 0..unsafe { (self.count)() } {
            let mut descriptor = Descriptor::default();
            let rc = unsafe { (self.describe)(index, &mut descriptor) };
            if rc != OK {
                return Err(self.error(rc));
            }
            result.push(descriptor);
        }
        Ok(result)
    }

    pub fn find(&self, id: &str) -> Result<Descriptor, Error> {
        let id = CString::new(id).map_err(|_| self.error(1))?;
        let mut descriptor = Descriptor::default();
        let rc = unsafe { (self.find)(id.as_ptr(), &mut descriptor) };
        if rc == OK { Ok(descriptor) } else { Err(self.error(rc)) }
    }

    pub fn create(&self, kind: &str, id: &str, policy: Policy) -> Result<Engine<'_>, Error> {
        let kind = CString::new(kind).map_err(|_| self.error(1))?;
        let id = CString::new(id).map_err(|_| self.error(1))?;
        let mut policy = policy;
        policy.struct_size = std::mem::size_of::<Policy>() as u32;
        let mut handle = std::ptr::null_mut();
        let rc = unsafe { (self.create)(kind.as_ptr(), id.as_ptr(), &policy, &mut handle) };
        if rc != OK {
            return Err(self.error(rc));
        }
        Ok(Engine { facade: self, handle })
    }
}

/// Engine handle borrowed from its `Facade`.
pub struct Engine<'a> {
    facade: &'a Facade,
    handle: *mut c_void,
}

impl Drop for Engine<'_> {
    fn drop(&mut self) {
        unsafe { (self.facade.destroy)(self.handle) }
    }
}

impl Engine<'_> {
    pub fn recognize(
        &self,
        rgb: &[u8],
        width: i32,
        height: i32,
        options: Option<&Options>,
    ) -> Result<(Vec<Block>, Summary), Error> {
        if (width <= 0 || height <= 0)
            || rgb.len() < (width as usize) * (height as usize) * 3
        {
            return Err(self.facade.error(1));
        }
        let mut count: i32 = 0;
        let probe = unsafe {
            (self.facade.recognize)(
                self.handle, rgb.as_ptr(), width, height,
                std::ptr::null(), std::ptr::null_mut(), 0, &mut count,
                std::ptr::null_mut(),
            )
        };
        if probe != OK && probe != BUFFER_TOO_SMALL {
            return Err(self.facade.error(probe));
        }
        if count == 0 {
            return Ok((Vec::new(), Summary::default()));
        }
        let mut blocks = vec![Block::default(); count as usize];
        let mut summary = Summary { struct_size: std::mem::size_of::<Summary>() as u32, ..Default::default() };
        let defaults = Options { struct_size: std::mem::size_of::<Options>() as u32, language_hint: std::ptr::null(), orientation_hint: -1 };
        let rc = unsafe {
            (self.facade.recognize)(
                self.handle, rgb.as_ptr(), width, height,
                options.unwrap_or(&defaults), blocks.as_mut_ptr(), count,
                &mut count, &mut summary,
            )
        };
        if rc != OK {
            return Err(self.facade.error(rc));
        }
        blocks.truncate(count.max(0) as usize);
        Ok((blocks, summary))
    }
}

// Keep PhantomData imported for documentation of the borrow in Engine.
#[allow(dead_code)]
type EngineBorrow<'a> = PhantomData<&'a Facade>;
