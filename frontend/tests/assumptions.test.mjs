import assert from "node:assert/strict";
import test from "node:test";
import {
  assumptionLabel, changeMeaning, changeUnit, compareSolutions, unitOf,
} from "../assumptions.js";

const symbol = "\\lambda";
const first = { title: "Identify the symbol", latex: symbol, note: "Parsed." };
const previous = { steps_json: [first], verification_status: "verified", error_note: null };

test("switches meanings without mutating units or the previous assumptions", () => {
  const context = { [symbol]: { meaning: "wavelength", unit: "m" }, k: "wavenumber" };
  const next = changeMeaning(context, symbol, "decay_constant");
  assert.equal(assumptionLabel(context, symbol), "wavelength (m)");
  assert.equal(assumptionLabel(next, symbol), "decay constant (m)");
  assert.equal(next.k, context.k);
  assert.deepEqual(compareSolutions(previous, structuredClone(previous)), {
    changes: [null], removed: [], verificationChanged: false, noteChanged: false,
  });
});

test("editing a unit preserves the meaning and other shared units", () => {
  const context = { [symbol]: "eigenvalue", units: { [symbol]: "m", t: "s" } };
  const next = changeUnit(context, symbol, "dimensionless");
  assert.equal(unitOf(context, symbol), "m");
  assert.equal(unitOf(next, symbol), "dimensionless");
  assert.deepEqual(next.units, { t: "s" });
  assert.equal(changeUnit(next, symbol, "")[symbol], "eigenvalue");
});

test("detects changed, added and removed steps independently of verification", () => {
  const current = {
    verification_status: "unverified", error_note: "Incompatible units.",
    steps_json: [{ ...first, note: "Revised." }, { ...first, latex: "2" }],
  };
  assert.deepEqual(compareSolutions(previous, current), {
    changes: ["Changed", "Added"], removed: [], verificationChanged: true, noteChanged: true,
  });
  assert.deepEqual(compareSolutions(current, previous).removed, [current.steps_json[1]]);
  const statusOnly = compareSolutions(previous, { ...current, steps_json: [first] });
  assert.deepEqual(statusOnly.changes, [null]);
  assert.equal(statusOnly.verificationChanged, true);
});
