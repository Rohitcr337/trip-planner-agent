import { beforeEach, describe, expect, it } from "vitest";
import { applyResize, clampFractions, COLUMN_KEYS, DEFAULT_FRACTIONS, LAYOUT_PRESETS, MIN_COLUMN_WIDTHS, normaliseFractions, readLayout, resetPair, writeLayout } from "../layout.js";

const widths = COLUMN_KEYS.map((key) => MIN_COLUMN_WIDTHS[key]);

beforeEach(() => window.localStorage.clear());

describe("layout fractions", () => {
  it("uses the documented presets and balanced default", () => {
    expect(LAYOUT_PRESETS.balanced).toEqual([0.24, 0.44, 0.32]);
    expect(LAYOUT_PRESETS.widePlan).toEqual([0.20, 0.54, 0.26]);
    expect(LAYOUT_PRESETS.wideMap).toEqual([0.22, 0.36, 0.42]);
    expect(DEFAULT_FRACTIONS).toEqual(LAYOUT_PRESETS.balanced);
    expect(normaliseFractions([2, 2])).toEqual([0.5, 0.5]);
  });

  it("clamps columns to their minimums and keeps the total at one", () => {
    const result = clampFractions([0.1, 0.1, 0.8], 1200, widths);
    const px = result.map((fraction) => fraction * 1200);
    expect(px[0]).toBeGreaterThanOrEqual(280 - 1e-6);
    expect(px[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(px[2]).toBeGreaterThanOrEqual(320 - 1e-6);
    expect(result.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
  });

  it("re-clamps stored fractions when the container shrinks", () => {
    const wide = clampFractions(LAYOUT_PRESETS.wideMap, 1400, widths);
    const narrow = clampFractions(wide, 1120, widths);
    const px = narrow.map((fraction) => fraction * 1120);
    widths.forEach((minimum, index) => expect(px[index]).toBeGreaterThanOrEqual(minimum - 1e-6));
    expect(narrow.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
  });

  it("never lets resized neighbours cross a minimum", () => {
    const start = [0.3, 0.4, 0.3];
    const right = applyResize(start, 1, 5000, 1200, widths);
    const left = applyResize(start, 1, -5000, 1200, widths);
    const rightPx = right.map((fraction) => fraction * 1200);
    const leftPx = left.map((fraction) => fraction * 1200);
    expect(rightPx[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(rightPx[2]).toBeGreaterThanOrEqual(320 - 1e-6);
    expect(leftPx[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(leftPx[2]).toBeGreaterThanOrEqual(320 - 1e-6);
    expect(right.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
    expect(left.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
  });

  it("resets only the divider's neighbours to the default ratio", () => {
    const custom = [0.4, 0.3, 0.3];
    const reset = resetPair(custom, 0);
    expect(reset[0] / (reset[0] + reset[1])).toBeCloseTo(DEFAULT_FRACTIONS[0] / (DEFAULT_FRACTIONS[0] + DEFAULT_FRACTIONS[1]), 8);
    expect(reset[2]).toBeCloseTo(custom[2], 8);
    expect(resetPair(custom, 1)[1] / (resetPair(custom, 1)[1] + resetPair(custom, 1)[2])).toBeCloseTo(DEFAULT_FRACTIONS[1] / (DEFAULT_FRACTIONS[1] + DEFAULT_FRACTIONS[2]), 8);
  });

  it("stores and restores fractions under the new key and ignores the old one", () => {
    window.localStorage.setItem("cairn_layout", JSON.stringify({ mode: "focus", widths: {} }));
    expect(readLayout()).toBeNull();
    writeLayout(LAYOUT_PRESETS.widePlan);
    expect(window.localStorage.getItem("cairn_column_layout")).toContain("0.2");
    expect(readLayout()).toEqual(LAYOUT_PRESETS.widePlan);
    writeLayout([0, -1, Number.NaN]);
    expect(readLayout()).toEqual(LAYOUT_PRESETS.widePlan);
  });

  it("handles invalid input without exceeding the container", () => {
    expect(clampFractions([0, -1, Number.NaN], 1200, widths).every((value) => Number.isFinite(value))).toBe(true);
    const result = applyResize([0.2, 0.5, 0.3], 0, 16, 1200, widths);
    expect(result.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
  });
});
