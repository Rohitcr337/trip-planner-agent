export const LAYOUT_STORAGE_KEY = "cairn_column_layout";
export const LAYOUT_PRESETS = {
  balanced: [0.24, 0.44, 0.32],
  widePlan: [0.20, 0.54, 0.26],
  wideMap: [0.22, 0.36, 0.42],
};
export const LAYOUT_PRESET_NAMES = {
  balanced: "Balanced",
  widePlan: "Wide plan",
  wideMap: "Wide map",
};
export const COLUMN_KEYS = ["form", "plan", "map"];
export const MIN_COLUMN_WIDTHS = { form: 280, plan: 440, map: 320 };
export const DIVIDER_WIDTH = 12;
export const DEFAULT_FRACTIONS = LAYOUT_PRESETS.balanced;

const sum = (values) => values.reduce((total, value) => total + value, 0);

function validFractions(fractions, length = COLUMN_KEYS.length) {
  return Array.isArray(fractions) && fractions.length === length && fractions.every((value) => Number.isFinite(value) && value > 0);
}

export function normaliseFractions(fractions) {
  const total = sum(fractions);
  if (!Number.isFinite(total) || total <= 0) return fractions.map(() => 1 / fractions.length);
  return fractions.map((value) => value / total);
}

export function clampFractions(fractions, availableWidth, minimumWidths = COLUMN_KEYS.map((key) => MIN_COLUMN_WIDTHS[key])) {
  if (!validFractions(fractions, minimumWidths.length) || !Number.isFinite(availableWidth) || availableWidth <= 0) {
    return normaliseFractions(fractions.map((value) => (Number.isFinite(value) && value > 0 ? value : 1)));
  }
  const minimums = minimumWidths.map((width) => Math.max(0, Number(width) || 0));
  const minimumTotal = sum(minimums);
  if (minimumTotal >= availableWidth) {
    return minimums.map((width) => width / minimumTotal);
  }
  let px = normaliseFractions(fractions).map((fraction) => fraction * availableWidth);
  const fixed = new Array(px.length).fill(false);
  for (let pass = 0; pass < px.length + 2; pass += 1) {
    let changed = false;
    px.forEach((value, index) => {
      if (!fixed[index] && value < minimums[index] - 1e-6) {
        px[index] = minimums[index];
        fixed[index] = true;
        changed = true;
      }
    });
    const total = sum(px);
    if (Math.abs(total - availableWidth) <= 1e-6) break;
    const freeIndexes = px.map((_, index) => (fixed[index] ? -1 : index)).filter((index) => index >= 0);
    const freeTotal = sum(freeIndexes.map((index) => px[index]));
    if (freeIndexes.length === 0 || freeTotal <= 0) break;
    const diff = total - availableWidth;
    px = px.map((value, index) => {
      if (fixed[index]) return value;
      return value - (diff * value) / freeTotal;
    });
    if (!changed && Math.abs(sum(px) - availableWidth) <= 1e-6) break;
  }
  const total = sum(px);
  return px.map((value) => value / (Number.isFinite(total) && total > 0 ? total : availableWidth));
}

export function applyResize(fractions, index, deltaPx, availableWidth, minimumWidths = COLUMN_KEYS.map((key) => MIN_COLUMN_WIDTHS[key])) {
  if (!validFractions(fractions, minimumWidths.length) || index < 0 || index + 1 >= fractions.length) {
    return normaliseFractions(fractions);
  }
  const clamped = clampFractions(fractions, availableWidth, minimumWidths);
  if (!Number.isFinite(availableWidth) || availableWidth <= 0 || !Number.isFinite(deltaPx)) return clamped;
  const px = clamped.map((fraction) => fraction * availableWidth);
  const othersMin = (skip) => sum(minimumWidths.filter((_, column) => column !== skip));
  const leftCap = availableWidth - othersMin(index);
  const rightCap = availableWidth - othersMin(index + 1);
  const low = Math.max(minimumWidths[index] - px[index], px[index + 1] - rightCap);
  const high = Math.min(leftCap - px[index], px[index + 1] - minimumWidths[index + 1]);
  if (high < low) return clamped;
  const delta = Math.min(Math.max(deltaPx, low), high);
  const next = px.slice();
  next[index] += delta;
  next[index + 1] -= delta;
  const total = sum(next);
  return next.map((value) => value / (Number.isFinite(total) && total > 0 ? total : availableWidth));
}

export function resetPair(fractions, index, defaults = DEFAULT_FRACTIONS) {
  if (!validFractions(fractions) || index < 0 || index + 1 >= fractions.length || !validFractions(defaults)) {
    return normaliseFractions(fractions);
  }
  const pairTotal = fractions[index] + fractions[index + 1];
  const defaultTotal = defaults[index] + defaults[index + 1];
  if (defaultTotal <= 0) return normaliseFractions(fractions);
  const next = fractions.slice();
  next[index] = (defaults[index] / defaultTotal) * pairTotal;
  next[index + 1] = (defaults[index + 1] / defaultTotal) * pairTotal;
  return normaliseFractions(next);
}

export function readLayout() {
  try {
    const raw = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    return validFractions(parsed.fractions) ? parsed.fractions.slice() : null;
  } catch {
    return null;
  }
}

export function writeLayout(fractions) {
  try {
    if (!validFractions(fractions)) return;
    window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify({ fractions: normaliseFractions(fractions) }));
  } catch {
    // Layout preferences are optional when storage is unavailable.
  }
}
