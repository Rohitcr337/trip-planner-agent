export const PREFERENCES_STORAGE_KEY = "cairn_trip_preferences";

const FIELDS = [
  "destination",
  "days",
  "budget",
  "interests",
  "otherInterests",
  "style",
  "startDate",
  "withChildren",
  "diet",
  "planningMode",
];
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function realDate(value) {
  if (!ISO_DATE.test(String(value || ""))) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

export function preferencesPayload(values = {}) {
  const payload = {};
  for (const field of FIELDS) {
    if (values[field] === undefined) continue;
    if (field === "interests" && Array.isArray(values[field])) {
      payload[field] = values[field].filter((item) => typeof item === "string");
    } else if (field === "withChildren") {
      payload[field] = values[field] === true;
    } else if (field === "diet") {
      payload[field] = values[field] === "vegetarian" ? "vegetarian" : "any";
    } else if (field === "planningMode") {
      payload[field] = values[field] === "multi_agent" ? "multi_agent" : "workflow";
    } else {
      payload[field] = values[field];
    }
  }
  return payload;
}

export function sanitizePreferences(values = {}, options = {}) {
  const names = new Set((options.destinations || []).map((destination) => destination.name));
  const styles = new Set(options.styles || []);
  const suggestions = new Set(options.interest_suggestions || []);
  const { min = 1, max = 7 } = options.day_range || {};
  const clean = {};
  if (names.size) clean.destination = names.has(values.destination) ? values.destination : "";
  if (min && max) {
    const days = Number(values.days);
    clean.days = Number.isInteger(days) && days >= min && days <= max ? String(days) : String(Math.min(Math.max(3, min), max));
  }
  clean.budget = typeof values.budget === "string" ? values.budget : values.budget == null ? "" : String(values.budget);
  clean.interests = Array.isArray(values.interests) ? values.interests.filter((item) => typeof item === "string") : [];
  if (suggestions.size) clean.interests = clean.interests.filter((item) => suggestions.has(item));
  clean.otherInterests = typeof values.otherInterests === "string" ? values.otherInterests : "";
  clean.style = styles.has(values.style) ? values.style : "";
  clean.startDate = realDate(values.startDate) ? values.startDate : "";
  clean.withChildren = values.withChildren === true;
  clean.diet = values.diet === "vegetarian" ? "vegetarian" : "any";
  clean.planningMode = values.planningMode === "multi_agent" && options.multi_agent_available === true ? "multi_agent" : "workflow";
  return clean;
}

export function readStoredPreferences(options = {}) {
  try {
    const raw = window.localStorage.getItem(PREFERENCES_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return sanitizePreferences(parsed, options);
  } catch {
    return null;
  }
}

export function writeStoredPreferences(values = {}) {
  try {
    window.localStorage.setItem(PREFERENCES_STORAGE_KEY, JSON.stringify(preferencesPayload(values)));
  } catch {
    // Storage can be unavailable in private browsing; the form still works.
  }
}

export function clearStoredPreferences() {
  try {
    window.localStorage.removeItem(PREFERENCES_STORAGE_KEY);
  } catch {
    // Storage can be unavailable in private browsing; the form still works.
  }
}
