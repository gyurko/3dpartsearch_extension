// Unit tests for extension/smart.js — run: node tests/test_smart.mjs
import assert from "node:assert/strict";
import { analyze, variants, score, stem } from "../extension/smart.js";

const labels = q => analyze(q).concepts.map(c => c.label);
const rank = (q, titles) => {
  const a = analyze(q);
  return titles.map(t => [score(a, { title: t }), t]).sort((x, y) => y[0] - x[0]).map(r => r[1]);
};

// stemming
assert.equal(stem("enclosures"), "enclosure");
assert.equal(stem("holders"), "holder");
assert.equal(stem("boxes"), "box");
assert.equal(stem("mounted"), "mount");

// filler words dropped, phrases kept together, typos normalised
assert.deepEqual(labels("I need something to hold my phone on my bike handlebars"), ["hold", "phone", "bike", "handlebars"]);
assert.deepEqual(labels("raspberry pi 5 case"), ["raspberry pi 5", "case"]);
assert.deepEqual(labels("rasberry pi 4 braket for 2020 extrusion"), ["raspberry pi 4", "bracket", "2020 extrusion"]);

// variants: original first, a synonym-swapped form, capped at 3, no duplicates
const v = variants("raspberry pi 5 case");
assert.equal(v[0], "raspberry pi 5 case");
assert.ok(v.length >= 2 && v.length <= 3);
assert.ok(v.includes("raspberry pi 5 enclosure"));
assert.equal(variants("esp32 box")[1], "esp32 case");            // model numbers aren't "swapped" to punctuation variants

// ranking: synonyms, plurals, typos match; model number mismatch ranks below
const r = rank("raspberry pi 5 case", ["Benchy", "Pi 4 case", "RPi5 enclosure - snap fit", "Rasbery Pi 5 enclosur"]);
assert.equal(r[r.length - 1], "Benchy");
assert.ok(r.indexOf("Pi 4 case") > r.indexOf("RPi5 enclosure - snap fit"));
assert.ok(r.indexOf("Pi 4 case") > r.indexOf("Rasbery Pi 5 enclosur"));

const r2 = rank("phone holder bike", ["Desk phone stand", "Bicycle Phone Mount", "Calibration cube"]);
assert.equal(r2[0], "Bicycle Phone Mount");

// AI synonyms extend a concept
const a = analyze("widget thingamajig", [["thingamajig", "doohickey"]]);
assert.ok(a.concepts[1].alts.includes("doohickey"));

console.log("smart.js: all tests passed");
