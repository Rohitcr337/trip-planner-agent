import { describe, expect, it } from "vitest";
import { applyResize, clampFractions, defaultFractions, normaliseFractions } from "../layout.js";

const widths = [300, 440, 340];

describe("layout fractions", () => {
  it("clamps columns to their minimums and keeps the total at one", () => {
    const result = clampFractions([0.1, 0.1, 0.8], 1200, widths);
    const px = result.map((fraction) => fraction * 1200);
    expect(px[0]).toBeGreaterThanOrEqual(300 - 1e-6);
    expect(px[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(px[2]).toBeGreaterThanOrEqual(340 - 1e-6);
    expect(result.reduce((total, fraction) => total + fraction, 0)).toBeCloseTo(1, 8);
  });

  it("never lets resized neighbours cross a minimum", () => {
    const start = [0.3, 0.4, 0.3];
    const right = applyResize(start, 1, 5000, 1200, widths);
    const left = applyResize(start, 1, -5000, 1200, widths);
    const rightPx = right.map((fraction) => fraction * 1200);
    const leftPx = left.map((fraction) => fraction * 1200);
    expect(rightPx[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(rightPx[2]).toBeGreaterThanOrEqual(340 - 1e-6);
    expect(leftPx[1]).toBeGreaterThanOrEqual(440 - 1e-6);
    expect(leftPx[2]).toBeGreaterThanOrEqual(340 - 1e-6);
  });

  it("restores defaults and normalises bad input", () => {
    expect(defaultFractions("focus", 2).reduce((total, value) => total + value, 0)).toBeCloseTo(1, 8);
    expect(normaliseFractions([2, 2])).toEqual([0.5, 0.5]);
    expect(clampFractions([0, -1, Number.NaN], 1200, widths).every((value) => Number.isFinite(value))).toBe(true);
  });
});
