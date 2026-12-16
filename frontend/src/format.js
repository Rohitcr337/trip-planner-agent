const rupees = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const dates = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const INR_AMOUNT = /INR\s?(\d[\d,]*(?:\.\d+)?)/gi;

export function formatInr(value) {
  return `₹${rupees.format(value)}`;
}

export function formatStopCost(value) {
  if (value === null || value === undefined) return "";
  if (value === 0) return "Free";
  return `${formatInr(value)} est.`;
}

export function formatDate(value) {
  return dates.format(new Date(`${value}T00:00:00Z`));
}

const PLAIN_WORDS = [
  [/unverified/gi, "not in our guides"],
  [/passages/gi, "guide notes"],
  [/passage/gi, "guide note"],
  [/excerpts/gi, "quotes"],
  [/excerpt/gi, "quote"],
  [/candidates/gi, "places"],
  [/candidate/gi, "place"],
  [/provider/gi, "planner"],
  [/revisions/gi, "edits"],
  [/revision/gi, "edit"],
  [/checks/gi, "reviews"],
  [/traced?/gi, "build notes"],
  [/agents?/gi, "helpers"],
  [/tokens?/gi, "sign-in details"],
];

export function plainLanguage(value) {
  const cleaned = String(value ?? "").replace(/^offline sample;\s*/i, "");
  const text = PLAIN_WORDS.reduce((current, [pattern, replacement]) => current.replace(pattern, replacement), cleaned);
  return text.replace(INR_AMOUNT, (_match, amount) => `₹${rupees.format(Number(String(amount).replace(/,/g, "")))}`);
}

export function visibleStopNote(value) {
  const note = String(value ?? "").trim();
  if (!note || /^(?:offline sample|sample)\b/i.test(note)) return "";
  return note;
}

export function visibleArea(area, destination) {
  const value = String(area ?? "").trim();
  const target = String(destination ?? "").trim();
  if (!value || (target && value.toLowerCase() === target.toLowerCase())) return "";
  return value;
}

export function guideQuote(value, limit = 200) {
  const text = String(value ?? "").trim();
  if (text.length <= limit) return text;
  const window = text.slice(0, limit);
  const sentences = [...window.matchAll(/[.!?](?=\s|$)/g)];
  const sentence = sentences.at(-1);
  if (sentence) return window.slice(0, sentence.index + 1).trim();
  const trimmed = window.trimEnd();
  const word = Math.max(trimmed.lastIndexOf(" "), trimmed.lastIndexOf("\n"), trimmed.lastIndexOf("\t"));
  if (word > 0) return `${trimmed.slice(0, word).trim()}…`;
  return `${trimmed}…`;
}

export function weatherUnavailableReason(status) {
  const reason = String(status?.reason || "").trim();
  if (!reason) return "Forecast unavailable.";
  if (/no start date/i.test(reason)) return "Add a start date to include the forecast.";
  if (/outside (?:the )?forecast window|forecast is unavailable for/i.test(reason)) return "The forecast only covers the next 16 days, so we could not check the weather for your dates.";
  return `Forecast unavailable: ${reason}`;
}

export function hasStopCoordinates(stop) {
  return Number.isFinite(stop?.lat) && Number.isFinite(stop?.lon) && Math.abs(stop.lat) <= 90 && Math.abs(stop.lon) <= 180;
}

export function draftHasCoordinates(draft) {
  return Boolean((draft?.days || []).some((day) => (day.stops || []).some(hasStopCoordinates)));
}
