// Command sampleWinGoTest is the KylinOCR Go consumer sample.
//
// It links the Go binding (wrappers/go), loads the staged core through the
// published C ABI and exercises the cross-language E2E inventory the same way
// the cpp / python / dart samples do. The JSON report it writes is graded by
// test/e2e/run_e2e.py.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"

	"gitee.com/KylinLab/KylinOCR/wrappers/go"
)

const (
	detModel = "det/ch_PP-OCRv4_det_infer.onnx"
	recModel = "rec/ch_PP-OCRv4_rec_infer.onnx"
	dictFile = "rec/ppocr_keys_v1.txt"
	clsModel = "cls/ch_ppocr_mobile_v2.0_cls.onnx"

	maxBoxes     = 256
	maxResults   = 256
	truncatedLen = 15
)

type fixture struct {
	Name   string
	Width  int
	Height int
	RGB    []byte
}

var fixtureNames = []string{
	"upright", "det", "page", "line", "mri", "page_cw180",
}

type args struct {
	fixtures string
	models   string
	libDir   string
	out      string
	threads  int
	cases    string
}

func main() {
	var opts args
	flag.StringVar(&opts.fixtures, "fixtures", "", "fixture directory")
	flag.StringVar(&opts.models, "models", "", "model directory")
	flag.StringVar(&opts.libDir, "lib-dir", "", "staged core lib directory")
	flag.StringVar(&opts.out, "out", "", "report path")
	flag.IntVar(&opts.threads, "threads", 4, "C10 worker threads")
	flag.StringVar(&opts.cases, "case", "", "comma-separated case subset")
	flag.Parse()

	os.Exit(run(opts))
}

func run(opts args) int {
	selected := parseCaseList(opts.cases)
	report := map[string]interface{}{
		"schema":   "kylinocr-e2e/v1",
		"lang":     "go",
		"sample":   "sampleWinGoTest",
		"platform": platformName(),
		"artifact": artifactInfo(opts.libDir),
		"fixtures": fixtureNames,
		"models":   []string{clsModel, detModel, recModel, dictFile},
	}
	cases := []map[string]interface{}{}

	fixtures, fixtureErr := loadFixtures(opts.fixtures)
	if fixtureErr != nil && needsC06(selected) {
		fmt.Fprintf(os.Stderr, "fixtures: %v\n", fixtureErr)
		return 2
	}
	models := modelPaths(opts.models)

	// Or the loader directories go before System32 on Windows (see the binding
	// doc); the harness only prepends them to PATH, which Windows ranks below
	// System32 for dependency resolution.
	registerLoaderDirs(opts.libDir)

	ctx := &context{
		opts:     opts,
		models:   models,
		fixtures: fixtures,
	}

	allCases := []struct {
		id   string
		fn   func(*context) caseResult
	}{
		{"C01", caseC01},
		{"C02", caseC02},
		{"C03", caseC03},
		{"C04", caseC04},
		{"C05", caseC05},
		{"C06", caseC06},
		{"C07", caseC07},
		{"C08", caseC08},
		{"C10", caseC10},
		{"C11", caseC11},
		{"C12", caseC12},
		{"C17", caseC17},
		{"C18", caseC18},
	}
	passed, failed := 0, 0
	for _, item := range allCases {
		if !selected[item.id] {
			continue
		}
		result := item.fn(ctx)
		entry := map[string]interface{}{
			"id":     item.id,
			"status": statusFor(result),
		}
		if result.detail != nil {
			entry["detail"] = result.detail
		}
		if result.message != "" {
			entry["message"] = result.message
		}
		if result.passed {
			passed++
		} else {
			failed++
		}
		cases = append(cases, entry)
	}
	report["cases"] = cases
	report["summary"] = map[string]interface{}{
		"total": len(cases), "passed": passed, "failed": failed, "skipped": 0,
	}

	if opts.out != "" {
		if err := writeReport(opts.out, report); err != nil {
			fmt.Fprintf(os.Stderr, "write report: %v\n", err)
			return 2
		}
	}
	if failed > 0 {
		return 3
	}
	return 0
}

type context struct {
	opts     args
	models   map[string]string
	fixtures map[string]fixture
}

type caseResult struct {
	passed  bool
	detail  map[string]interface{}
	message string
}

func pass(detail map[string]interface{}) caseResult {
	return caseResult{passed: true, detail: detail}
}

func fail(detail map[string]interface{}, message string) caseResult {
	return caseResult{passed: false, detail: detail, message: message}
}

func statusFor(result caseResult) string {
	if result.passed {
		return "pass"
	}
	return "fail"
}

// ------------------------------------------------------------------ cases

func caseC01(ctx *context) caseResult {
	libraries, symbols := kylinocr.Probe(ctx.opts.libDir)
	detail := map[string]interface{}{
		"libraries": libraries,
		"symbols":   symbols,
		"expected":  17,
		"failures":  0,
	}
	if libraries != 4 || symbols != 17 {
		return fail(detail, fmt.Sprintf("loaded %d/4 libraries, resolved %d/17 symbols",
			libraries, symbols))
	}
	return pass(detail)
}

func caseC02(ctx *context) caseResult {
	name := "page"
	image, ok := ctx.fixtures[name]
	if !ok {
		return fail(map[string]interface{}{"fixture": name}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	engine, err := lib.NewCls(ctx.models["cls"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer engine.Close()
	orientation, err := engine.Classify(image.RGB, image.Width, image.Height)
	if err != nil {
		return fail(nil, err.Error())
	}
	detail := map[string]interface{}{
		"fixture": name, "orientation": orientation, "expected": 0,
	}
	if orientation != 0 {
		return fail(detail, fmt.Sprintf("expected 0, got %d", orientation))
	}
	return pass(detail)
}

func caseC03(ctx *context) caseResult {
	name := "page_cw180"
	image, ok := ctx.fixtures[name]
	if !ok {
		return fail(map[string]interface{}{"fixture": name}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	engine, err := lib.NewCls(ctx.models["cls"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer engine.Close()
	orientation, err := engine.Classify(image.RGB, image.Width, image.Height)
	if err != nil {
		return fail(nil, err.Error())
	}
	detail := map[string]interface{}{
		"fixture": name, "orientation": orientation, "expected": 1,
	}
	if orientation != 1 {
		return fail(detail, fmt.Sprintf("expected 1, got %d", orientation))
	}
	return pass(detail)
}

func caseC04(ctx *context) caseResult {
	image, ok := ctx.fixtures["det"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "det"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	det, err := lib.NewDet(ctx.models["det"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer det.Close()
	boxes, err := det.Detect(image.RGB, image.Width, image.Height, maxBoxes)
	if err != nil {
		return fail(nil, err.Error())
	}
	minScore := 1.0
	inBounds := true
	for _, box := range boxes {
		if float64(box.Score) < minScore {
			minScore = float64(box.Score)
		}
		for i := 0; i < 4; i++ {
			if box.X[i] < 0 || box.X[i] > float32(image.Width) ||
				box.Y[i] < 0 || box.Y[i] > float32(image.Height) {
				inBounds = false
			}
		}
	}
	detail := map[string]interface{}{
		"count": len(boxes), "minScore": round4(minScore), "inBounds": inBounds,
	}
	if len(boxes) < 1 || !inBounds || minScore < 0.5 {
		return fail(detail, fmt.Sprintf("count=%d inBounds=%v minScore=%.4f",
			len(boxes), inBounds, minScore))
	}
	return pass(detail)
}

func caseC05(ctx *context) caseResult {
	image, ok := ctx.fixtures["line"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "line"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	rec, err := lib.NewRec(ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer rec.Close()
	text, confidence, err := rec.Recognize(image.RGB, image.Width, image.Height)
	if err != nil {
		return fail(nil, err.Error())
	}
	detail := map[string]interface{}{
		"text": text, "confidence": round4(float64(confidence)),
		"textLength": len([]byte(text)),
	}
	if text == "" || confidence < 0.5 {
		return fail(detail, "empty text or confidence below 0.5")
	}
	return pass(detail)
}

type fixtureAggregate struct {
	blocks        int
	text          string
	avgConfidence float64
	hasLabel      bool
	recall        float64
	sequential    float64
	accuracy      float64
}

func (aggregate fixtureAggregate) detail() map[string]interface{} {
	return map[string]interface{}{
		"blocks":        aggregate.blocks,
		"text":          aggregate.text,
		"avgConfidence": round4(aggregate.avgConfidence),
		"hasLabel":      aggregate.hasLabel,
		"recall":        round4(aggregate.recall),
		"sequential":    round4(aggregate.sequential),
		"accuracy":      round4(aggregate.accuracy),
	}
}

func runFixture(ocr *kylinocr.Ocr, image fixture, labelPath string) (fixtureAggregate, error) {
	blocks, err := ocr.Recognize(image.RGB, image.Width, image.Height, maxResults)
	if err != nil {
		return fixtureAggregate{}, err
	}
	aggregate := fixtureAggregate{blocks: len(blocks), accuracy: 1, recall: 1, sequential: 1}
	actual := []rune{}
	parts := make([]string, 0, len(blocks))
	confidenceSum := 0.0
	for _, block := range blocks {
		parts = append(parts, block.Text)
		confidenceSum += float64(block.Confidence)
		actual = append(actual, []rune(normalize(block.Text))...)
	}
	aggregate.text = strings.Join(parts, "\n")
	if len(blocks) > 0 {
		aggregate.avgConfidence = confidenceSum / float64(len(blocks))
	}
	label, hasLabel := readTextFile(labelPath)
	if hasLabel {
		aggregate.hasLabel = true
		expected := []rune(normalize(label))
		aggregate.recall = charSetRecall(expected, actual)
		sequenceBase := len(expected)
		if len(actual) > sequenceBase {
			sequenceBase = len(actual)
		}
		if sequenceBase > 0 {
			aggregate.sequential = 1 - levenshtein(expected, actual)/float64(sequenceBase)
		} else {
			aggregate.sequential = 1
		}
		aggregate.accuracy = math.Max(aggregate.sequential, aggregate.recall)
	}
	return aggregate, nil
}

func caseC06(ctx *context) caseResult {
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	ocr, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer ocr.Close()

	entries := []map[string]interface{}{}
	ok := true
	firstError := ""
	for _, name := range []string{"det", "page", "mri"} {
		image, exists := ctx.fixtures[name]
		if !exists {
			return fail(map[string]interface{}{"fixture": name}, "fixture missing")
		}
		aggregate, err := runFixture(ocr, image, filepath.Join(ctx.opts.fixtures, name+".txt"))
		if err != nil {
			return fail(map[string]interface{}{"fixture": name}, err.Error())
		}
		entries = append(entries, map[string]interface{}{
			"name": name, "result": aggregate.detail(),
		})
		if aggregate.blocks < 1 || aggregate.blocks > maxResults ||
			aggregate.recall < 0.85 || aggregate.sequential < 0.85 {
			ok = false
			if firstError == "" {
				firstError = fmt.Sprintf(
					"%s: blocks=%d recall=%.4f sequential=%.4f",
					name, aggregate.blocks, aggregate.recall, aggregate.sequential)
			}
		}
	}
	detail := map[string]interface{}{"fixtures": entries}
	if !ok {
		return fail(detail, firstError)
	}
	return pass(detail)
}

func caseC07(ctx *context) caseResult {
	image, ok := ctx.fixtures["upright"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "upright"}, "fixture missing")
	}
	// `Rotate180` needs the core loaded; load explicitly so the case does not
	// depend on an earlier case having done it (running `--case C07` alone must
	// work, not return nil).
	if _, err := kylinocr.Load(ctx.opts.libDir); err != nil {
		return fail(nil, err.Error())
	}
	rotated := kylinocr.Rotate180(image.RGB, image.Width, image.Height)
	if rotated == nil {
		return fail(nil, "core rotate180 returned no buffer")
	}
	reference := rotateReference(image.RGB, image.Width, image.Height)
	matches := len(rotated) == len(reference)
	if matches {
		for i := range rotated {
			if rotated[i] != reference[i] {
				matches = false
				break
			}
		}
	}
	roundTrip := kylinocr.Rotate180(rotated, image.Width, image.Height)
	roundTripOK := len(roundTrip) == len(image.RGB)
	if roundTripOK {
		for i := range image.RGB {
			if roundTrip[i] != image.RGB[i] {
				roundTripOK = false
				break
			}
		}
	}
	digest := sha256.Sum256(rotated)
	detail := map[string]interface{}{
		"bytes": len(rotated), "matchesReference": matches,
		"roundTrip": roundTripOK, "sha256": hex.EncodeToString(digest[:]),
	}
	if !matches || !roundTripOK {
		return fail(detail, "core rotation disagrees with the independent reference")
	}
	return pass(detail)
}

func caseC08(ctx *context) caseResult {
	missing := filepath.Join(ctx.opts.models, "does-not-exist.onnx")
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	ocrRefused := false
	ocrError := ""
	if engine, err := lib.NewOcr(missing, missing, missing); err != nil {
		ocrRefused = true
		ocrError = err.Error()
	} else {
		engine.Close()
	}
	detRefused := false
	detError := ""
	if engine, err := lib.NewDet(missing); err != nil {
		detRefused = true
		detError = err.Error()
	} else {
		engine.Close()
	}
	detail := map[string]interface{}{
		"ocrRefused": ocrRefused, "detRefused": detRefused,
		"ocrError": ocrError, "detError": detError,
	}
	if !ocrRefused || ocrError == "" || !detRefused || detError == "" {
		return fail(detail, "a missing model did not surface an error message")
	}
	return pass(detail)
}

func caseC10(ctx *context) caseResult {
	image, ok := ctx.fixtures["page"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "page"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	labelPath := filepath.Join(ctx.opts.fixtures, "page.txt")
	referenceEngine, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	reference, err := runFixture(referenceEngine, image, labelPath)
	referenceEngine.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	threads := ctx.opts.threads
	if threads < 1 {
		threads = 1
	}
	iterations := 10
	var wait sync.WaitGroup
	var lock sync.Mutex
	mismatches := 0
	failures := []string{}
	for worker := 0; worker < threads; worker++ {
		wait.Add(1)
		go func() {
			defer wait.Done()
			engine, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
			if err != nil {
				lock.Lock()
				failures = append(failures, err.Error())
				lock.Unlock()
				return
			}
			defer engine.Close()
			for i := 0; i < iterations; i++ {
				sample, err := runFixture(engine, image, labelPath)
				if err != nil {
					lock.Lock()
					failures = append(failures, err.Error())
					lock.Unlock()
					return
				}
				if sample.blocks != reference.blocks || sample.text != reference.text ||
					math.Abs(sample.accuracy-reference.accuracy) > 1e-3 {
					lock.Lock()
					mismatches++
					lock.Unlock()
				}
			}
		}()
	}
	wait.Wait()
	detail := map[string]interface{}{
		"threads": threads, "iterationsPerThread": iterations,
		"referenceBlocks": reference.blocks, "mismatches": mismatches,
	}
	if len(failures) > 0 {
		return fail(detail, failures[0])
	}
	if reference.blocks == 0 || mismatches != 0 {
		return fail(detail, "concurrent runs diverged from the single-thread reference")
	}
	return pass(detail)
}

func caseC11(ctx *context) caseResult {
	image, ok := ctx.fixtures["line"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "line"}, "fixture missing")
	}
	page, hasPage := ctx.fixtures["page"]
	if !hasPage {
		return fail(map[string]interface{}{"fixture": "page"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	rec, err := lib.NewRec(ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	full, _, err := rec.Recognize(image.RGB, image.Width, image.Height)
	rec.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	rec, err = lib.NewRec(ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	truncated, _, err := rec.RecognizeWithSize(image.RGB, image.Width, image.Height, 16)
	rec.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	// BOTH bounds matter (mirrors the python reference): `<= truncatedLen` alone would
	// let a core that ignores out_text_size and returns "" pass, because
	// strings.HasPrefix(full, "") is trivially true and 0 <= truncatedLen.
	truncationHeld := len([]byte(truncated)) >= 1 &&
		len([]byte(truncated)) <= truncatedLen &&
		strings.HasPrefix(full, truncated)

	ocr, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	blocks, err := ocr.Recognize(page.RGB, page.Width, page.Height, 64)
	ocr.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	longest := 0
	multibyte := 0
	for _, block := range blocks {
		if len([]byte(block.Text)) > longest {
			longest = len([]byte(block.Text))
		}
		if len([]byte(block.Text)) != len([]rune(block.Text)) {
			multibyte++
		}
	}
	detail := map[string]interface{}{
		"blocks": len(blocks), "maxTextLen": longest,
		"multibyteBlocks": multibyte, "truncatedBytes": len([]byte(truncated)),
		"truncationHeld": truncationHeld,
	}
	if len(blocks) == 0 || multibyte == 0 || !truncationHeld || longest > 1023 {
		return fail(detail, "text length handling did not hold")
	}
	return pass(detail)
}

func caseC12(ctx *context) caseResult {
	image, ok := ctx.fixtures["det"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "det"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	det, err := lib.NewDet(ctx.models["det"])
	if err != nil {
		return fail(nil, err.Error())
	}
	boxes, err := det.Detect(image.RGB, image.Width, image.Height, 1)
	det.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	ocr, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	blocks, err := ocr.Recognize(image.RGB, image.Width, image.Height, 1)
	ocr.Close()
	if err != nil {
		return fail(nil, err.Error())
	}
	firstText := ""
	if len(blocks) > 0 {
		firstText = blocks[0].Text
	}
	detail := map[string]interface{}{
		"detMax": 1, "detCount": len(boxes), "ocrMax": 1, "ocrCount": len(blocks),
		"firstText": firstText,
	}
	if len(boxes) > 1 || len(blocks) > 1 {
		return fail(detail, "max_* was not honoured")
	}
	return pass(detail)
}

func caseC17(ctx *context) caseResult {
	image, ok := ctx.fixtures["page"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "page"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	ocr, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer ocr.Close()
	var reference []kylinocr.Block
	mismatches := 0
	repeats := 5
	for i := 0; i < repeats; i++ {
		blocks, err := ocr.Recognize(image.RGB, image.Width, image.Height, maxResults)
		if err != nil {
			return fail(nil, err.Error())
		}
		if i == 0 {
			reference = blocks
			continue
		}
		if !sameBlocks(reference, blocks) {
			mismatches++
		}
	}
	text := aggregateText(reference)
	detail := map[string]interface{}{
		"repeats": repeats, "blocks": len(reference), "mismatches": mismatches,
		"text": text,
	}
	if len(reference) == 0 || mismatches != 0 {
		return fail(detail, "repeated runs were not deterministic")
	}
	return pass(detail)
}

func caseC18(ctx *context) caseResult {
	image, ok := ctx.fixtures["page"]
	if !ok {
		return fail(map[string]interface{}{"fixture": "page"}, "fixture missing")
	}
	lib, err := kylinocr.Load(ctx.opts.libDir)
	if err != nil {
		return fail(nil, err.Error())
	}
	ocr, err := lib.NewOcr(ctx.models["det"], ctx.models["rec"], ctx.models["dict"])
	if err != nil {
		return fail(nil, err.Error())
	}
	defer ocr.Close()
	capped, err := ocr.Recognize(image.RGB, image.Width, image.Height, 3)
	if err != nil {
		return fail(nil, err.Error())
	}
	full, err := ocr.Recognize(image.RGB, image.Width, image.Height, maxResults)
	if err != nil {
		return fail(nil, err.Error())
	}
	// A cap that yields three EMPTY blocks is not a filled buffer: the reference
	// sample requires every returned block to carry text.
	filled := true
	for _, block := range capped {
		if block.Text == "" {
			filled = false
			break
		}
	}
	capEnforced := len(full) > len(capped) && len(capped) > 0 && len(capped) <= 3 && filled
	detail := map[string]interface{}{
		"count": len(capped), "fullCount": len(full),
		"capEnforced": capEnforced, "filled": filled,
	}
	if !capEnforced {
		return fail(detail, "out_count cap was not enforced")
	}
	return pass(detail)
}

// ------------------------------------------------------------- helpers

func parseCaseList(raw string) map[string]bool {
	if strings.TrimSpace(raw) == "" {
		all := map[string]bool{}
		for _, id := range []string{
			"C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08",
			"C10", "C11", "C12", "C17", "C18",
		} {
			all[id] = true
		}
		return all
	}
	selected := map[string]bool{}
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part != "" {
			selected[part] = true
		}
	}
	return selected
}

func needsC06(selected map[string]bool) bool { return selected["C06"] }

func modelPaths(root string) map[string]string {
	return map[string]string{
		"cls":  filepath.Join(root, filepath.FromSlash(clsModel)),
		"det":  filepath.Join(root, filepath.FromSlash(detModel)),
		"rec":  filepath.Join(root, filepath.FromSlash(recModel)),
		"dict": filepath.Join(root, filepath.FromSlash(dictFile)),
	}
}

func loadFixtures(root string) (map[string]fixture, error) {
	out := map[string]fixture{}
	for _, name := range fixtureNames {
		path := filepath.Join(root, name+".rgb")
		data, err := os.ReadFile(path)
		if err != nil {
			return out, fmt.Errorf("missing fixture %s: %w", path, err)
		}
		if len(data) < 8 {
			return out, fmt.Errorf("fixture %s is too short", path)
		}
		width := int(int32(binaryLE(data[0:4])))
		height := int(int32(binaryLE(data[4:8])))
		if width <= 0 || height <= 0 || len(data) != 8+width*height*3 {
			return out, fmt.Errorf("fixture %s has an inconsistent header", path)
		}
		out[name] = fixture{Name: name, Width: width, Height: height, RGB: data[8:]}
	}
	return out, nil
}

func binaryLE(b []byte) uint32 {
	return uint32(b[0]) | uint32(b[1])<<8 | uint32(b[2])<<16 | uint32(b[3])<<24
}

func readTextFile(path string) (string, bool) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", false
	}
	return strings.TrimSpace(string(data)), true
}

func aggregateText(blocks []kylinocr.Block) string {
	parts := make([]string, 0, len(blocks))
	for _, block := range blocks {
		parts = append(parts, block.Text)
	}
	return strings.Join(parts, "\n")
}

func sameBlocks(expected, actual []kylinocr.Block) bool {
	if len(expected) != len(actual) {
		return false
	}
	for i := range expected {
		if expected[i].Text != actual[i].Text {
			return false
		}
		if math.Abs(float64(expected[i].Confidence)-float64(actual[i].Confidence)) > 1e-3 {
			return false
		}
	}
	return true
}

func rotateReference(rgb []byte, width, height int) []byte {
	out := make([]byte, len(rgb))
	pixels := width * height
	for i := 0; i < pixels; i++ {
		src := i * 3
		dst := (pixels - 1 - i) * 3
		out[dst] = rgb[src]
		out[dst+1] = rgb[src+1]
		out[dst+2] = rgb[src+2]
	}
	return out
}

func normalize(text string) string {
	var builder strings.Builder
	for _, r := range text {
		if isIgnorable(r) {
			continue
		}
		builder.WriteRune(r)
	}
	return builder.String()
}

// isIgnorable mirrors the python reference EXACTLY (sampleMacPythonTest
// `is_ignorable`): whitespace plus the 20 punctuation/marker code points. The
// recall metric compares against a 0.85 gate across languages, so a different
// ignored set here would make Go's C06 number meaningfully different from every
// other wrapper's on punctuation-heavy text.
func isIgnorable(r rune) bool {
	switch r {
	case ' ', '\t', '\n', '\r':
		return true
	}
	punctuation := []rune{
		'\uFF0C', '\u3002', '\uFF1A', '\uFF1B', '\u3001', '\uFF08', '\uFF09',
		'(', ')', '\u00B7', '\u2022', '\u25AA', '.', '"',
		'\'', '`', '\u2026', '\uFF0D', '-', '\u2014',
	}
	for _, p := range punctuation {
		if r == p {
			return true
		}
	}
	return false
}

func charSetRecall(expected, actual []rune) float64 {
	if len(expected) == 0 {
		return 1
	}
	want := map[rune]int{}
	for _, r := range expected {
		want[r]++
	}
	got := map[rune]int{}
	for _, r := range actual {
		got[r]++
	}
	hits := 0
	for r, count := range want {
		if got[r] < count {
			hits += got[r]
		} else {
			hits += count
		}
	}
	return float64(hits) / float64(len(expected))
}

func levenshtein(a, b []rune) float64 {
	rows := len(a)
	cols := len(b)
	previous := make([]int, cols+1)
	current := make([]int, cols+1)
	for j := 0; j <= cols; j++ {
		previous[j] = j
	}
	for i := 1; i <= rows; i++ {
		current[0] = i
		for j := 1; j <= cols; j++ {
			cost := 1
			if a[i-1] == b[j-1] {
				cost = 0
			}
			current[j] = minInt(current[j-1]+1, previous[j]+1, previous[j-1]+cost)
		}
		previous, current = current, previous
	}
	return float64(previous[cols])
}

func minInt(values ...int) int {
	best := values[0]
	for _, value := range values[1:] {
		if value < best {
			best = value
		}
	}
	return best
}

func round4(value float64) float64 {
	return math.Round(value*10000) / 10000
}

func platformName() string {
	arch := runtime.GOARCH
	if arch == "amd64" {
		arch = "x64"
	}
	return runtime.GOOS + "-" + arch
}

func artifactInfo(libDir string) map[string]interface{} {
	info := map[string]interface{}{"core": "", "sha256": ""}
	candidates := []string{"kylin_ocr.dll", "libkylin_ocr.so", "libkylin_ocr.dylib"}
	for _, name := range candidates {
		path := filepath.Join(libDir, name)
		data, err := os.ReadFile(path)
		if err != nil {
			continue
		}
		digest := sha256.Sum256(data)
		info["core"] = name
		info["sha256"] = hex.EncodeToString(digest[:])
		break
	}
	return info
}

func registerLoaderDirs(libDir string) {
	seen := map[string]bool{}
	entries := append([]string{libDir}, filepath.SplitList(os.Getenv("PATH"))...)
	for _, entry := range entries {
		if entry == "" || seen[entry] {
			continue
		}
		seen[entry] = true
		if strings.Contains(strings.ToLower(entry), `\windows\system32`) {
			continue
		}
		if fileExists(filepath.Join(entry, "onnxruntime.dll")) {
			_ = kylinocr.AddDllDirectory(entry)
		}
	}
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func writeReport(path string, report map[string]interface{}) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	encoded, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, append(encoded, '\n'), 0o644)
}
