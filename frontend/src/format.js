const rupees = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const dates = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

export function formatInr(value) {
  return `Rs ${rupees.format(value)}`;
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
  return PLAIN_WORDS.reduce((text, [pattern, replacement]) => text.replace(pattern, replacement), String(value ?? ""));
}

export function weatherUnavailableReason(status) {
  const reason = String(status?.reason || "").trim();
  if (!reason) return "Forecast unavailable.";
  if (/no start date/i.test(reason)) return "Add a start date to include the forecast.";
  if (/outside (?:the )?forecast window|forecast is unavailable for/i.test(reason)) return "A forecast is not available for those dates.";
  return `Forecast unavailable: ${reason}`;
}
