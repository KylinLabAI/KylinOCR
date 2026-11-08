//! sampleWinRustTest — the KylinOCR Rust consumer sample.
//!
//! Drives the safe Rust binding (`wrappers/rust/kylin-ocr`) through the same
//! cross-language E2E inventory as the cpp / python / go samples and writes a
//! `kylinocr-e2e/v1` JSON report graded by `test/e2e/run_e2e.py`.
//!
//! The sample is the RUNNER, never the oracle: it reports measured values and
//! the harness compares them with `test/e2e/golden.json`.

use std::collections::HashMap;
use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

use kylin_ocr::{Error, Library};

const DET_MODEL: &str = "det/ch_PP-OCRv4_det_infer.onnx";
const REC_MODEL: &str = "rec/ch_PP-OCRv4_rec_infer.onnx";
const DICT_FILE: &str = "rec/ppocr_keys_v1.txt";
const CLS_MODEL: &str = "cls/ch_ppocr_mobile_v2.0_cls.onnx";

const MAX_RESULTS: usize = 256;
const MAX_BOXES: usize = 256;
const TRUNCATED_LEN: usize = 15;

const FIXTURE_NAMES: [&str; 6] = ["upright", "det", "page", "line", "mri", "page_cw180"];

const CASE_IDS: [&str; 13] = [
    "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C10", "C11", "C12", "C17", "C18",
];

// --------------------------------------------------------------------- JSON

enum Json {
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<Json>),
    Obj(Vec<(&'static str, Json)>),
}

impl Json {
    fn num(value: f64) -> Json {
        Json::Num(value)
    }

    fn string(value: impl Into<String>) -> Json {
        Json::Str(value.into())
    }

    fn arr(items: Vec<Json>) -> Json {
        Json::Arr(items)
    }

    fn obj(entries: Vec<(&'static str, Json)>) -> Json {
        Json::Obj(entries)
    }

    fn write(&self, out: &mut String) {
        match self {
            Json::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
            Json::Num(value) => {
                if value.is_finite() {
                    let _ = write!(out, "{value}");
                } else {
                    out.push_str("null");
                }
            }
            Json::Str(value) => write_string(value, out),
            Json::Arr(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    item.write(out);
                }
                out.push(']');
            }
            Json::Obj(entries) => {
                out.push('{');
                for (index, (key, value)) in entries.iter().enumerate() {
                    if index > 0 {
                        out.push(',');
                    }
                    write_string(key, out);
                    out.push(':');
                    value.write(out);
                }
                out.push('}');
            }
        }
    }
}

fn write_string(value: &str, out: &mut String) {
    out.push('"');
    for character in value.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            other if (other as u32) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", other as u32);
            }
            other => out.push(other),
        }
    }
    out.push('"');
}

// -------------------------------------------------------------------- input

struct Args {
    fixtures: PathBuf,
    models: PathBuf,
    lib_dir: PathBuf,
    out: Option<PathBuf>,
    threads: usize,
    cases: Option<String>,
}

fn parse_args() -> Result<Args, String> {
    let mut fixtures = PathBuf::new();
    let mut models = PathBuf::new();
    let mut lib_dir = PathBuf::new();
    let mut out: Option<PathBuf> = None;
    let mut threads = 4usize;
    let mut cases: Option<String> = None;

    let mut iter = std::env::args().skip(1);
    while let Some(argument) = iter.next() {
        let (key, inline) = match argument.split_once('=') {
            Some((name, value)) => (name.to_string(), Some(value.to_string())),
            None => (argument.clone(), None),
        };
        let value = match inline {
            Some(value) => value,
            None => iter
                .next()
                .ok_or_else(|| format!("missing value for {key}"))?,
        };
        match key.as_str() {
            "--fixtures" => fixtures = PathBuf::from(value),
            "--models" => models = PathBuf::from(value),
            "--lib-dir" => lib_dir = PathBuf::from(value),
            "--out" => out = Some(PathBuf::from(value)),
            "--threads" => {
                threads = value
                    .parse::<usize>()
                    .map_err(|_| format!("invalid --threads value: {value}"))?
                    .max(1);
            }
            "--case" => cases = Some(value),
            other => return Err(format!("unknown argument: {other}")),
        }
    }
    if lib_dir.as_os_str().is_empty() {
        return Err("--lib-dir is required".to_string());
    }
    Ok(Args {
        fixtures,
        models,
        lib_dir,
        out,
        threads,
        cases,
    })
}

// ----------------------------------------------------------------- fixtures

struct Fixture {
    width: i32,
    height: i32,
    rgb: Vec<u8>,
}

fn load_fixtures(dir: &Path) -> Result<HashMap<String, Fixture>, String> {
    let mut fixtures = HashMap::new();
    for name in FIXTURE_NAMES {
        let path = dir.join(format!("{name}.rgb"));
        let data = std::fs::read(&path)
            .map_err(|error| format!("missing fixture {}: {error}", path.display()))?;
        if data.len() < 8 {
            return Err(format!("fixture {} is too short", path.display()));
        }
        let width = i32::from_le_bytes(data[0..4].try_into().unwrap());
        let height = i32::from_le_bytes(data[4..8].try_into().unwrap());
        if width <= 0 || height <= 0 {
            return Err(format!("fixture {} has an inconsistent header", path.display()));
        }
        let expected = 8 + width as usize * height as usize * 3;
        if data.len() != expected {
            return Err(format!("fixture {} has an inconsistent header", path.display()));
        }
        fixtures.insert(
            name.to_string(),
            Fixture {
                width,
                height,
                rgb: data[8..].to_vec(),
            },
        );
    }
    Ok(fixtures)
}

struct ModelPaths {
    cls: PathBuf,
    det: PathBuf,
    rec: PathBuf,
    dict: PathBuf,
}

impl ModelPaths {
    fn new(root: &Path) -> Self {
        Self {
            cls: join_relative(root, CLS_MODEL),
            det: join_relative(root, DET_MODEL),
            rec: join_relative(root, REC_MODEL),
            dict: join_relative(root, DICT_FILE),
        }
    }
}

fn join_relative(root: &Path, relative: &str) -> PathBuf {
    let mut path = root.to_path_buf();
    for segment in relative.split('/') {
        path.push(segment);
    }
    path
}

// -------------------------------------------------------------------- cases

struct Context {
    models: ModelPaths,
    fixtures: HashMap<String, Fixture>,
    fixtures_dir: PathBuf,
    lib_dir: PathBuf,
    threads: usize,
}

struct CaseResult {
    passed: bool,
    detail: Json,
    message: Option<String>,
}

fn pass(detail: Json) -> CaseResult {
    CaseResult {
        passed: true,
        detail,
        message: None,
    }
}

fn fail(detail: Json, message: impl Into<String>) -> CaseResult {
    CaseResult {
        passed: false,
        detail,
        message: Some(message.into()),
    }
}

fn case_c01(context: &Context) -> CaseResult {
    match Library::load(&context.lib_dir) {
        Ok(_) => pass(Json::obj(vec![
            ("libraries", Json::num(Library::LIBRARY_COUNT as f64)),
            ("symbols", Json::num(Library::SYMBOL_COUNT as f64)),
            ("expected", Json::num(Library::SYMBOL_COUNT as f64)),
            ("failures", Json::num(0.0)),
        ])),
        Err(error) => fail(
            Json::obj(vec![
                ("libraries", Json::num(0.0)),
                ("symbols", Json::num(0.0)),
                ("expected", Json::num(Library::SYMBOL_COUNT as f64)),
                ("failures", Json::num(1.0)),
            ]),
            error.message,
        ),
    }
}

fn imagery<'a>(context: &'a Context, name: &str) -> Result<&'a Fixture, CaseResult> {
    context.fixtures.get(name).ok_or_else(|| {
        fail(
            Json::obj(vec![("fixture", Json::string(name))]),
            "fixture missing",
        )
    })
}

fn case_c02(context: &Context) -> CaseResult {
    let name = "page";
    let image = match imagery(context, name) {
        Ok(image) => image,
        Err(result) => return result,
    };
    run_orientation(context, name, image, 0)
}

fn case_c03(context: &Context) -> CaseResult {
    let name = "page_cw180";
    let image = match imagery(context, name) {
        Ok(image) => image,
        Err(result) => return result,
    };
    run_orientation(context, name, image, 1)
}

fn run_orientation(context: &Context, name: &str, image: &Fixture, expected: i32) -> CaseResult {
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let cls = match library.open_cls(&context.models.cls) {
        Ok(cls) => cls,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let orientation = match cls.classify(&image.rgb, image.width, image.height) {
        Ok(value) => value,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let detail = Json::obj(vec![
        ("fixture", Json::string(name)),
        ("orientation", Json::num(orientation as f64)),
        ("expected", Json::num(expected as f64)),
    ]);
    if orientation != expected {
        return fail(detail, format!("expected {expected}, got {orientation}"));
    }
    pass(detail)
}

fn case_c04(context: &Context) -> CaseResult {
    let image = match imagery(context, "det") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let det = match library.open_det(&context.models.det) {
        Ok(det) => det,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let boxes = match det.detect(&image.rgb, image.width, image.height, MAX_BOXES) {
        Ok(boxes) => boxes,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let mut min_score = 1.0f64;
    let mut in_bounds = true;
    for text_box in &boxes {
        min_score = min_score.min(text_box.score as f64);
        for index in 0..4 {
            if text_box.x[index] < 0.0
                || text_box.x[index] > image.width as f32
                || text_box.y[index] < 0.0
                || text_box.y[index] > image.height as f32
            {
                in_bounds = false;
            }
        }
    }
    let detail = Json::obj(vec![
        ("count", Json::num(boxes.len() as f64)),
        ("minScore", Json::num(round4(min_score))),
        ("inBounds", Json::Bool(in_bounds)),
    ]);
    if boxes.is_empty() || !in_bounds || min_score < 0.5 {
        return fail(
            detail,
            format!(
                "count={} inBounds={in_bounds} minScore={min_score:.4}",
                boxes.len()
            ),
        );
    }
    pass(detail)
}

fn case_c05(context: &Context) -> CaseResult {
    let image = match imagery(context, "line") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let rec = match library.open_rec(&context.models.rec, &context.models.dict) {
        Ok(rec) => rec,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let (text, confidence) = match rec.recognize(&image.rgb, image.width, image.height) {
        Ok(value) => value,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let detail = Json::obj(vec![
        ("text", Json::string(&text)),
        ("confidence", Json::num(round4(confidence as f64))),
        ("textLength", Json::num(text.len() as f64)),
    ]);
    if text.is_empty() || confidence < 0.5 {
        return fail(detail, "empty text or confidence below 0.5");
    }
    pass(detail)
}

struct Aggregate {
    blocks: usize,
    text: String,
    avg_confidence: f64,
    has_label: bool,
    recall: f64,
    sequential: f64,
    accuracy: f64,
}

impl Aggregate {
    fn detail(&self) -> Json {
        Json::obj(vec![
            ("blocks", Json::num(self.blocks as f64)),
            ("text", Json::string(&self.text)),
            ("avgConfidence", Json::num(round4(self.avg_confidence))),
            ("hasLabel", Json::Bool(self.has_label)),
            ("recall", Json::num(round4(self.recall))),
            ("sequential", Json::num(round4(self.sequential))),
            ("accuracy", Json::num(round4(self.accuracy))),
        ])
    }
}

fn run_fixture(ocr: &kylin_ocr::Ocr<'_>, image: &Fixture, label: &Path) -> Result<Aggregate, Error> {
    let blocks = ocr.recognize(&image.rgb, image.width, image.height, MAX_RESULTS)?;
    let mut parts = Vec::with_capacity(blocks.len());
    let mut actual = Vec::new();
    let mut confidence_sum = 0.0f64;
    for block in &blocks {
        parts.push(block.text.clone());
        confidence_sum += block.confidence as f64;
        actual.extend(normalize(&block.text));
    }
    let mut aggregate = Aggregate {
        blocks: blocks.len(),
        text: parts.join("\n"),
        avg_confidence: if blocks.is_empty() {
            0.0
        } else {
            confidence_sum / blocks.len() as f64
        },
        has_label: false,
        recall: 1.0,
        sequential: 1.0,
        accuracy: 1.0,
    };
    if let Ok(label_text) = std::fs::read_to_string(label) {
        aggregate.has_label = true;
        let expected = normalize(&label_text);
        aggregate.recall = char_set_recall(&expected, &actual);
        let base = expected.len().max(actual.len());
        aggregate.sequential = if base == 0 {
            1.0
        } else {
            1.0 - levenshtein(&expected, &actual) / base as f64
        };
        aggregate.accuracy = aggregate.sequential.max(aggregate.recall);
    }
    Ok(aggregate)
}

fn case_c06(context: &Context) -> CaseResult {
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let ocr = match library.open_ocr(
        &context.models.det,
        &context.models.rec,
        &context.models.dict,
    ) {
        Ok(ocr) => ocr,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let mut entries = Vec::new();
    let mut ok = true;
    let mut first_error = String::new();
    for name in ["det", "page", "mri"] {
        let image = match imagery(context, name) {
            Ok(image) => image,
            Err(result) => return result,
        };
        let label = context.fixtures_dir.join(format!("{name}.txt"));
        let aggregate = match run_fixture(&ocr, image, &label) {
            Ok(aggregate) => aggregate,
            Err(error) => {
                return fail(
                    Json::obj(vec![("fixture", Json::string(name))]),
                    error.message,
                )
            }
        };
        entries.push(Json::obj(vec![
            ("name", Json::string(name)),
            ("result", aggregate.detail()),
        ]));
        if aggregate.blocks < 1
            || aggregate.blocks > MAX_RESULTS
            || aggregate.recall < 0.85
            || aggregate.sequential < 0.85
        {
            ok = false;
            if first_error.is_empty() {
                first_error = format!(
                    "{name}: blocks={} recall={:.4} sequential={:.4}",
                    aggregate.blocks, aggregate.recall, aggregate.sequential
                );
            }
        }
    }
    let detail = Json::obj(vec![("fixtures", Json::arr(entries))]);
    if !ok {
        return fail(detail, first_error);
    }
    pass(detail)
}

fn case_c07(context: &Context) -> CaseResult {
    let image = match imagery(context, "upright") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let rotated = match library.rotate180(&image.rgb, image.width, image.height) {
        Ok(rotated) => rotated,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let reference = rotate_reference(&image.rgb, image.width, image.height);
    let matches = rotated == reference;
    let round_trip = match library.rotate180(&rotated, image.width, image.height) {
        Ok(value) => value == image.rgb,
        Err(_) => false,
    };
    let detail = Json::obj(vec![
        ("bytes", Json::num(rotated.len() as f64)),
        ("matchesReference", Json::Bool(matches)),
        ("roundTrip", Json::Bool(round_trip)),
    ]);
    if !matches || !round_trip {
        return fail(detail, "core rotation disagrees with the independent reference");
    }
    pass(detail)
}

fn case_c08(context: &Context) -> CaseResult {
    let missing = context.models.cls.with_file_name("does-not-exist.onnx");
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let (ocr_refused, ocr_error) = match library.open_ocr(&missing, &missing, &missing) {
        Ok(_) => (false, String::new()),
        Err(error) => (true, error.message),
    };
    let (det_refused, det_error) = match library.open_det(&missing) {
        Ok(_) => (false, String::new()),
        Err(error) => (true, error.message),
    };
    let detail = Json::obj(vec![
        ("ocrRefused", Json::Bool(ocr_refused)),
        ("detRefused", Json::Bool(det_refused)),
        ("ocrError", Json::string(&ocr_error)),
        ("detError", Json::string(&det_error)),
    ]);
    if !ocr_refused || ocr_error.is_empty() || !det_refused || det_error.is_empty() {
        return fail(detail, "a missing model did not surface an error message");
    }
    pass(detail)
}

fn case_c10(context: &Context) -> CaseResult {
    let image = match imagery(context, "page") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let label = context.fixtures_dir.join("page.txt");
    let reference = {
        let engine = match library.open_ocr(
            &context.models.det,
            &context.models.rec,
            &context.models.dict,
        ) {
            Ok(engine) => engine,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match run_fixture(&engine, image, &label) {
            Ok(aggregate) => aggregate,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    let iterations = 10usize;
    let mismatches = AtomicUsize::new(0);
    let failures: Mutex<Vec<String>> = Mutex::new(Vec::new());
    std::thread::scope(|scope| {
        for _ in 0..context.threads {
            scope.spawn(|| {
                let engine = match library.open_ocr(
                    &context.models.det,
                    &context.models.rec,
                    &context.models.dict,
                ) {
                    Ok(engine) => engine,
                    Err(error) => {
                        failures.lock().unwrap().push(error.message);
                        return;
                    }
                };
                for _ in 0..iterations {
                    let sample = match run_fixture(&engine, image, &label) {
                        Ok(aggregate) => aggregate,
                        Err(error) => {
                            failures.lock().unwrap().push(error.message);
                            return;
                        }
                    };
                    if sample.blocks != reference.blocks
                        || sample.text != reference.text
                        || (sample.accuracy - reference.accuracy).abs() > 1e-3
                    {
                        mismatches.fetch_add(1, Ordering::Relaxed);
                    }
                }
            });
        }
    });
    let detail = Json::obj(vec![
        ("threads", Json::num(context.threads as f64)),
        ("iterationsPerThread", Json::num(iterations as f64)),
        ("referenceBlocks", Json::num(reference.blocks as f64)),
        (
            "mismatches",
            Json::num(mismatches.load(Ordering::Relaxed) as f64),
        ),
    ]);
    let failures = failures.into_inner().unwrap();
    if let Some(first) = failures.first() {
        return fail(detail, first.clone());
    }
    if reference.blocks == 0 || mismatches.load(Ordering::Relaxed) != 0 {
        return fail(
            detail,
            "concurrent runs diverged from the single-thread reference",
        );
    }
    pass(detail)
}

fn case_c11(context: &Context) -> CaseResult {
    let image = match imagery(context, "line") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let page = match imagery(context, "page") {
        Ok(page) => page,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let full = {
        let rec = match library.open_rec(&context.models.rec, &context.models.dict) {
            Ok(rec) => rec,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match rec.recognize(&image.rgb, image.width, image.height) {
            Ok((text, _)) => text,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    let truncated = {
        let rec = match library.open_rec(&context.models.rec, &context.models.dict) {
            Ok(rec) => rec,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match rec.recognize_with_capacity(&image.rgb, image.width, image.height, 16) {
            Ok((text, _)) => text,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    // BOTH bounds matter (mirrors the python reference): `<= TRUNCATED_LEN` alone
    // would let a core that ignores `out_text_size` and returns "" pass, because
    // `full.starts_with("")` is trivially true and 0 <= TRUNCATED_LEN.
    let truncation_held = !truncated.is_empty()
        && truncated.len() <= TRUNCATED_LEN
        && full.starts_with(&truncated);
    let blocks = {
        let ocr = match library.open_ocr(
            &context.models.det,
            &context.models.rec,
            &context.models.dict,
        ) {
            Ok(ocr) => ocr,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match ocr.recognize(&page.rgb, page.width, page.height, 64) {
            Ok(blocks) => blocks,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    let mut longest = 0usize;
    let mut multibyte = 0usize;
    for block in &blocks {
        longest = longest.max(block.text.len());
        if block.text.len() != block.text.chars().count() {
            multibyte += 1;
        }
    }
    let detail = Json::obj(vec![
        ("blocks", Json::num(blocks.len() as f64)),
        ("maxTextLen", Json::num(longest as f64)),
        ("multibyteBlocks", Json::num(multibyte as f64)),
        ("truncatedBytes", Json::num(truncated.len() as f64)),
        ("truncationHeld", Json::Bool(truncation_held)),
    ]);
    if blocks.is_empty() || multibyte == 0 || !truncation_held || longest > 1023 {
        return fail(detail, "text length handling did not hold");
    }
    pass(detail)
}

fn case_c12(context: &Context) -> CaseResult {
    let image = match imagery(context, "det") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let boxes = {
        let det = match library.open_det(&context.models.det) {
            Ok(det) => det,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match det.detect(&image.rgb, image.width, image.height, 1) {
            Ok(boxes) => boxes,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    let blocks = {
        let ocr = match library.open_ocr(
            &context.models.det,
            &context.models.rec,
            &context.models.dict,
        ) {
            Ok(ocr) => ocr,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match ocr.recognize(&image.rgb, image.width, image.height, 1) {
            Ok(blocks) => blocks,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        }
    };
    let first_text = blocks.first().map(|block| block.text.clone()).unwrap_or_default();
    let detail = Json::obj(vec![
        ("detMax", Json::num(1.0)),
        ("detCount", Json::num(boxes.len() as f64)),
        ("ocrMax", Json::num(1.0)),
        ("ocrCount", Json::num(blocks.len() as f64)),
        ("firstText", Json::string(first_text)),
    ]);
    if boxes.len() > 1 || blocks.len() > 1 {
        return fail(detail, "max_* was not honoured");
    }
    pass(detail)
}

fn case_c17(context: &Context) -> CaseResult {
    let image = match imagery(context, "page") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let ocr = match library.open_ocr(
        &context.models.det,
        &context.models.rec,
        &context.models.dict,
    ) {
        Ok(ocr) => ocr,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let repeats = 5usize;
    let mut reference: Option<Vec<kylin_ocr::Block>> = None;
    let mut mismatches = 0usize;
    for _ in 0..repeats {
        let blocks = match ocr.recognize(&image.rgb, image.width, image.height, MAX_RESULTS) {
            Ok(blocks) => blocks,
            Err(error) => return fail(Json::obj(vec![]), error.message),
        };
        match &reference {
            None => reference = Some(blocks),
            Some(expected) => {
                if !same_blocks(expected, &blocks) {
                    mismatches += 1;
                }
            }
        }
    }
    let reference = reference.unwrap_or_default();
    let text = reference
        .iter()
        .map(|block| block.text.clone())
        .collect::<Vec<_>>()
        .join("\n");
    let detail = Json::obj(vec![
        ("repeats", Json::num(repeats as f64)),
        ("blocks", Json::num(reference.len() as f64)),
        ("mismatches", Json::num(mismatches as f64)),
        ("text", Json::string(text)),
    ]);
    if reference.is_empty() || mismatches != 0 {
        return fail(detail, "repeated runs were not deterministic");
    }
    pass(detail)
}

fn case_c18(context: &Context) -> CaseResult {
    let image = match imagery(context, "page") {
        Ok(image) => image,
        Err(result) => return result,
    };
    let library = match Library::load(&context.lib_dir) {
        Ok(library) => library,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let ocr = match library.open_ocr(
        &context.models.det,
        &context.models.rec,
        &context.models.dict,
    ) {
        Ok(ocr) => ocr,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let capped = match ocr.recognize(&image.rgb, image.width, image.height, 3) {
        Ok(blocks) => blocks,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    let full = match ocr.recognize(&image.rgb, image.width, image.height, MAX_RESULTS) {
        Ok(blocks) => blocks,
        Err(error) => return fail(Json::obj(vec![]), error.message),
    };
    // A cap that yields three EMPTY blocks is not a filled buffer: the reference
    // sample requires every returned block to carry text.
    let filled = capped.iter().all(|block| !block.text.is_empty());
    let cap_enforced = full.len() > capped.len() && capped.len() == 3 && filled;
    let detail = Json::obj(vec![
        ("count", Json::num(capped.len() as f64)),
        ("fullCount", Json::num(full.len() as f64)),
        ("capEnforced", Json::Bool(cap_enforced)),
        ("filled", Json::Bool(filled)),
    ]);
    if !cap_enforced {
        return fail(detail, "out_count cap was not enforced");
    }
    pass(detail)
}

// ------------------------------------------------------------------ helpers

fn platform_name() -> String {
    let arch = match std::env::consts::ARCH {
        "x86_64" => "x64",
        "aarch64" => "arm64",
        other => other,
    };
    format!("{}-{}", std::env::consts::OS, arch)
}

fn parse_case_list(raw: Option<&str>) -> Vec<&'static str> {
    match raw {
        None => CASE_IDS.to_vec(),
        Some(value) if value.trim().is_empty() => CASE_IDS.to_vec(),
        Some(value) => value
            .split(',')
            .map(str::trim)
            .filter(|item| !item.is_empty())
            .filter_map(|item| CASE_IDS.iter().copied().find(|id| *id == item))
            .collect(),
    }
}

fn round4(value: f64) -> f64 {
    (value * 10000.0).round() / 10000.0
}

fn rotate_reference(rgb: &[u8], width: i32, height: i32) -> Vec<u8> {
    let pixels = width as usize * height as usize;
    let mut out = vec![0u8; rgb.len()];
    for index in 0..pixels {
        let source = index * 3;
        let target = (pixels - 1 - index) * 3;
        out[target] = rgb[source];
        out[target + 1] = rgb[source + 1];
        out[target + 2] = rgb[source + 2];
    }
    out
}

fn same_blocks(expected: &[kylin_ocr::Block], actual: &[kylin_ocr::Block]) -> bool {
    if expected.len() != actual.len() {
        return false;
    }
    expected.iter().zip(actual).all(|(left, right)| {
        left.text == right.text && (left.confidence - right.confidence).abs() <= 1e-3
    })
}

fn normalize(text: &str) -> Vec<char> {
    text.chars().filter(|character| !is_ignorable(*character)).collect()
}

fn is_ignorable(character: char) -> bool {
    if matches!(character, ' ' | '\t' | '\n' | '\r') {
        return true;
    }
    matches!(
        character,
        '\u{FF0C}'
            | '\u{3002}'
            | '\u{FF1A}'
            | '\u{FF1B}'
            | '\u{3001}'
            | '\u{FF08}'
            | '\u{FF09}'
            | '('
            | ')'
            | '\u{00B7}'
            | '\u{2022}'
            | '\u{25AA}'
            | '.'
            | '"'
            | '\''
            | '`'
            | '\u{2026}'
            | '\u{FF0D}'
            | '-'
            | '\u{2014}'
    )
}

fn char_set_recall(expected: &[char], actual: &[char]) -> f64 {
    if expected.is_empty() {
        return 1.0;
    }
    let mut want: HashMap<char, usize> = HashMap::new();
    for character in expected {
        *want.entry(*character).or_insert(0) += 1;
    }
    let mut got: HashMap<char, usize> = HashMap::new();
    for character in actual {
        *got.entry(*character).or_insert(0) += 1;
    }
    let mut hits = 0usize;
    for (character, count) in &want {
        hits += (*count).min(*got.get(character).unwrap_or(&0));
    }
    hits as f64 / expected.len() as f64
}

fn levenshtein(expected: &[char], actual: &[char]) -> f64 {
    let rows = expected.len();
    let columns = actual.len();
    let mut previous: Vec<usize> = (0..=columns).collect();
    let mut current = vec![0usize; columns + 1];
    for row in 1..=rows {
        current[0] = row;
        for column in 1..=columns {
            let cost = if expected[row - 1] == actual[column - 1] {
                0
            } else {
                1
            };
            current[column] = (current[column - 1] + 1)
                .min(previous[column] + 1)
                .min(previous[column - 1] + cost);
        }
        std::mem::swap(&mut previous, &mut current);
    }
    previous[columns] as f64
}

// --------------------------------------------------------------------- main

fn main() {
    match run() {
        Ok(code) => std::process::exit(code),
        Err(message) => {
            eprintln!("{message}");
            std::process::exit(2);
        }
    }
}

fn run() -> Result<i32, String> {
    let args = parse_args()?;
    let selected = parse_case_list(args.cases.as_deref());

    // Always fatal: 12 of the 13 cases read a fixture, so continuing with an
    // empty map would report "fixture missing" case-by-case at best and let C01
    // (which needs no fixture) pass over a broken fixture directory at worst.
    let fixtures = load_fixtures(&args.fixtures).map_err(|error| format!("fixtures: {error}"))?;
    let context = Context {
        models: ModelPaths::new(&args.models),
        fixtures,
        fixtures_dir: args.fixtures.clone(),
        lib_dir: args.lib_dir.clone(),
        threads: args.threads,
    };

    let all: Vec<(&'static str, fn(&Context) -> CaseResult)> = vec![
        ("C01", case_c01),
        ("C02", case_c02),
        ("C03", case_c03),
        ("C04", case_c04),
        ("C05", case_c05),
        ("C06", case_c06),
        ("C07", case_c07),
        ("C08", case_c08),
        ("C10", case_c10),
        ("C11", case_c11),
        ("C12", case_c12),
        ("C17", case_c17),
        ("C18", case_c18),
    ];

    let mut entries = Vec::new();
    let mut passed = 0usize;
    let mut failed = 0usize;
    for (id, function) in all {
        if !selected.contains(&id) {
            continue;
        }
        let result = function(&context);
        let mut entry = vec![
            ("id", Json::string(id)),
            ("status", Json::string(if result.passed { "pass" } else { "fail" })),
        ];
        entry.push(("detail", result.detail));
        if let Some(message) = result.message {
            entry.push(("message", Json::string(message)));
        }
        entries.push(Json::obj(entry));
        if result.passed {
            passed += 1;
        } else {
            failed += 1;
        }
    }

    let report = Json::obj(vec![
        ("schema", Json::string("kylinocr-e2e/v1")),
        ("lang", Json::string("rust")),
        ("sample", Json::string("sampleWinRustTest")),
        ("platform", Json::string(platform_name())),
        (
            "fixtures",
            Json::arr(FIXTURE_NAMES.iter().map(|name| Json::string(*name)).collect()),
        ),
        (
            "models",
            Json::arr(vec![
                Json::string(CLS_MODEL),
                Json::string(DET_MODEL),
                Json::string(REC_MODEL),
                Json::string(DICT_FILE),
            ]),
        ),
        ("cases", Json::arr(entries)),
        (
            "summary",
            Json::obj(vec![
                ("total", Json::num((passed + failed) as f64)),
                ("passed", Json::num(passed as f64)),
                ("failed", Json::num(failed as f64)),
                ("skipped", Json::num(0.0)),
            ]),
        ),
    ]);

    if let Some(path) = &args.out {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|error| format!("write report: {error}"))?;
        }
        let mut encoded = String::new();
        report.write(&mut encoded);
        encoded.push('\n');
        std::fs::write(path, encoded).map_err(|error| format!("write report: {error}"))?;
    }

    Ok(if failed > 0 { 3 } else { 0 })
}
