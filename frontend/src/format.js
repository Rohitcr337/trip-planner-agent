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
];

export function plainLanguage(value) {
  return PLAIN_WORDS.reduce((text, [pattern, replacement]) => text.replace(pattern, replacement), String(value ?? ""));
}
