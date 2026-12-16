export const LAYOUT_STORAGE_KEY = "cairn_layout";
export const LAYOUT_FOCUS = "focus";
export const LAYOUT_COLUMNS = "columns";
export const LAYOUT_MODES = [LAYOUT_FOCUS, LAYOUT_COLUMNS];
export const MIN_COLUMN_WIDTHS = { form: 300, plan: 440, map: 340 };
export const COLUMN_KEYS = ["form", "plan", "map"];
export const DEFAULT_FRACTIONS = {
  focus: [0.68, 0.32],
  columns: [0.24, 0.5, 0.26],
};

const sum = (values) => values.reduce((total, value) => total + value, 0);

function validFractions(fractions, length) {
  return Array.isArray(fractions) && fractions.length === length && fractions.every((value) => Number.isFinite(value) && value > 0);
}

export function defaultFractions(mode, columnCount) {
  const defaults = DEFAULT_FRACTIONS[mode] || DEFAULT_FRACTIONS.focus;
  const base = defaults.slice(0, columnCount);
  while (base.length < columnCount) base.push(base[base.length - 1] ?? 1);
  return normaliseFractions(base);
}

export function normaliseFractions(fractions) {
  const total = sum(fractions);
  if (!Number.isFinite(total) || total <= 0) return fractions.map(() => 1 / fractions.length);
  return fractions.map((value) => value / total);
}

export function clampFractions(fractions, availableWidth, minimumWidths) {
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

export function applyResize(fractions, index, deltaPx, availableWidth, minimumWidths) {
  if (!validFractions(fractions, minimumWidths.length) || index < 0 || index + 1 >= fractions.length) {
    return normaliseFractions(fractions);
  }
  const clamped = clampFractions(fractions, availableWidth, minimumWidths);
  if (!Number.isFinite(availableWidth) || availableWidth <= 0 || !Number.isFinite(deltaPx)) return clamped;
  const px = clamped.map((fraction) => fraction * availableWidth);
  const pair = px[index] + px[index + 1];
  const minimumLeft = minimumWidths[index];
  const minimumRight = minimumWidths[index + 1];
  const low = minimumLeft - px[index];
  const high = px[index + 1] - minimumRight;
  if (high < low) return clamped;
  const delta = Math.min(Math.max(deltaPx, low), high);
  const next = px.slice();
  next[index] += delta;
  next[index + 1] -= delta;
  const total = sum(next);
  return next.map((value) => value / (Number.isFinite(total) && total > 0 ? total : availableWidth));
}

export function fractionsForColumns(columns, stored) {
  const count = columns.length;
  const fallback = defaultFractions(columns[0]?.mode || LAYOUT_FOCUS, count);
  if (!validFractions(stored, count)) return fallback;
  return stored;
}

export function readLayout() {
  try {
    const raw = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    return {
      mode: LAYOUT_MODES.includes(parsed.mode) ? parsed.mode : LAYOUT_FOCUS,
      widths: parsed.widths && typeof parsed.widths === "object" ? parsed.widths : {},
    };
  } catch {
    return null;
  }
}

export function writeLayout(layout) {
  try {
    window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(layout));
  } catch {
    // Layout preferences are optional when storage is unavailable.
  }
}
