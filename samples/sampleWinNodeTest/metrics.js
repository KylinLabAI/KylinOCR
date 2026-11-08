'use strict';

// Shared text metrics for sampleWinNodeTest and its C10 worker.
//
// Mirrors the reference python runner: whitespace and the common punctuation
// set are ignored before recall / edit-distance are computed, so the numbers
// are comparable across languages that transcribe the same line differently.

function isIgnorable(codePoint) {
  if (codePoint === 0x20 || codePoint === 0x09 || codePoint === 0x0a || codePoint === 0x0d) {
    return true;
  }
  const punctuation = [
    0xff0c, 0x3002, 0xff1a, 0xff1b, 0x3001, 0xff08, 0xff09,
    0x28, 0x29, 0x00b7, 0x2022, 0x25aa, 0x2e, 0x22,
    0x27, 0x60, 0x2026, 0xff0d, 0x2d, 0x2014,
  ];
  return punctuation.includes(codePoint);
}

function normalize(text) {
  return Array.from(text)
    .map((character) => character.codePointAt(0))
    .filter((codePoint) => !isIgnorable(codePoint));
}

function charSetRecall(expected, actual) {
  if (expected.length === 0) {
    return 1.0;
  }
  const want = new Map();
  for (const codePoint of expected) {
    want.set(codePoint, (want.get(codePoint) || 0) + 1);
  }
  const got = new Map();
  for (const codePoint of actual) {
    got.set(codePoint, (got.get(codePoint) || 0) + 1);
  }
  let hits = 0;
  for (const [codePoint, count] of want) {
    hits += Math.min(count, got.get(codePoint) || 0);
  }
  return hits / expected.length;
}

function levenshtein(expected, actual) {
  const rows = expected.length;
  const columns = actual.length;
  let previous = new Array(columns + 1);
  for (let column = 0; column <= columns; column += 1) {
    previous[column] = column;
  }
  for (let row = 1; row <= rows; row += 1) {
    const current = new Array(columns + 1);
    current[0] = row;
    for (let column = 1; column <= columns; column += 1) {
      const cost = expected[row - 1] === actual[column - 1] ? 0 : 1;
      current[column] = Math.min(
        current[column - 1] + 1,
        previous[column] + 1,
        previous[column - 1] + cost
      );
    }
    previous = current;
  }
  return previous[columns];
}

function round4(value) {
  return Math.round(value * 10000) / 10000;
}

function aggregate(blocks, labelText) {
  const parts = [];
  const actual = [];
  let confidenceSum = 0;
  for (const block of blocks) {
    parts.push(block.text);
    confidenceSum += block.confidence;
    actual.push(...normalize(block.text));
  }
  const result = {
    blocks: blocks.length,
    text: parts.join('\n'),
    avgConfidence: blocks.length === 0 ? 0 : confidenceSum / blocks.length,
    hasLabel: labelText !== null,
    recall: 1.0,
    sequential: 1.0,
    accuracy: 1.0,
  };
  if (labelText !== null) {
    const expected = normalize(labelText);
    result.recall = charSetRecall(expected, actual);
    const base = Math.max(expected.length, actual.length);
    result.sequential = base === 0 ? 1.0 : 1.0 - levenshtein(expected, actual) / base;
    result.accuracy = Math.max(result.sequential, result.recall);
  }
  return result;
}

function aggregateDetail(result) {
  return {
    blocks: result.blocks,
    text: result.text,
    avgConfidence: round4(result.avgConfidence),
    hasLabel: result.hasLabel,
    recall: round4(result.recall),
    sequential: round4(result.sequential),
    accuracy: round4(result.accuracy),
  };
}

module.exports = {
  aggregate,
  aggregateDetail,
  charSetRecall,
  levenshtein,
  normalize,
  round4,
};
