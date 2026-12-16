import { formatDate, formatInr, plainLanguage, visibleArea, visibleStopNote } from "./format.js";

const TIME_SLOTS = { morning: "Morning", afternoon: "Afternoon", evening: "Evening" };
const CALENDAR_TIMES = { morning: "09:00", afternoon: "13:00", evening: "18:00" };

function slotLabel(slot) {
  return TIME_SLOTS[slot] || slot || "Any time";
}

function formatDuration(minutes) {
  if (minutes === null || minutes === undefined) return "";
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return hours ? `${hours}h ${remainder}m` : `${remainder}m`;
}

export function itineraryText(request = {}, result = {}) {
  const draft = result?.draft || {};
  const destination = request?.destination || draft?.city || "Your trip";
  const lines = [`${destination} itinerary`, "", "Costs are estimates.", ""];
  const days = Array.isArray(draft.days) ? draft.days : [];
  if (!days.length) {
    lines.push("No itinerary was drafted.", "");
    return lines.join("\n");
  }

  days.forEach((day) => {
    const date = day.date ? ` — ${formatDate(day.date)}` : "";
    lines.push(`Day ${day.day}${date}`);
    (day.stops || []).forEach((stop, index) => {
      lines.push(`${index + 1}. ${slotLabel(stop.time_slot)}: ${stop.name}`);
      const details = [
        visibleArea(stop.area, destination),
        formatDuration(stop.duration_minutes),
        stop.est_cost_inr === null || stop.est_cost_inr === undefined ? "" : `${formatInr(stop.est_cost_inr)} est.`,
      ].filter(Boolean).join(" · ");
      if (details) lines.push(`   ${details}`);
      const note = visibleStopNote(stop.notes);
      if (note) lines.push(`   ${plainLanguage(note)}`);
    });
    lines.push("");
  });

  if (draft.total_est_cost_inr !== null && draft.total_est_cost_inr !== undefined) {
    lines.push(`Total estimate: ${formatInr(draft.total_est_cost_inr)}`, "");
  }
  return lines.join("\n");
}

export function escapeIcsText(value) {
  return String(value ?? "")
    .replace(/\\/g, "\\\\")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,")
    .replace(/\r?\n/g, "\\n");
}

function foldIcsLine(line) {
  if (line.length <= 75) return line;
  const parts = [];
  let rest = line;
  while (rest.length > 75) {
    parts.push(rest.slice(0, 75));
    rest = ` ${rest.slice(75)}`;
  }
  parts.push(rest);
  return parts.join("\r\n");
}

function icsDate(value) {
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString().slice(0, 10).replace(/-/g, "");
}

function addDays(value, days) {
  const date = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return "";
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function stampValue(stamp) {
  const date = stamp instanceof Date && !Number.isNaN(stamp.getTime()) ? stamp : new Date();
  return date.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
}

export function calendarStartDate(request = {}, result = {}) {
  if (request.start_date) return request.start_date;
  return (result?.draft?.days || []).find((day) => day.date)?.date || "";
}

export function calendarIcs(request = {}, result = {}, { stamp } = {}) {
  const start = calendarStartDate(request, result);
  const days = Array.isArray(result?.draft?.days) ? result.draft.days : [];
  if (!start || !days.length) return "";

  const events = [];
  const stamped = stampValue(stamp);
  days.forEach((day) => {
    const date = day.date || addDays(start, (day.day || 1) - 1);
    const dayStamp = icsDate(date);
    if (!dayStamp) return;
    (day.stops || []).forEach((stop, index) => {
      const time = CALENDAR_TIMES[stop.time_slot] || "09:00";
      const [hour, minute] = time.split(":");
      const endHour = String((Number(hour) + 1) % 24).padStart(2, "0");
      const area = stop.area ? ` · ${stop.area}` : "";
      const cost = stop.est_cost_inr === null || stop.est_cost_inr === undefined ? "" : ` · Est. ${formatInr(stop.est_cost_inr)}`;
      const duration = stop.duration_minutes ? ` · ${formatDuration(stop.duration_minutes)}` : "";
      events.push([
        "BEGIN:VEVENT",
        `UID:cairn-${date}-${day.day}-${index}@trip-planner`,
        `DTSTAMP:${stamped}`,
        `DTSTART:${dayStamp}T${time.replace(":", "")}00`,
        `DTEND:${dayStamp}T${endHour}${minute}00`,
        `SUMMARY:${escapeIcsText(stop.name)}`,
        `DESCRIPTION:${escapeIcsText(`Day ${day.day}: ${stop.name}${area}${duration}${cost}`)}`,
        "END:VEVENT",
      ]);
    });
  });

  if (!events.length) return "";
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Cairn//Trip Planner//EN", "CALSCALE:GREGORIAN"];
  for (const event of events) lines.push(...event);
  lines.push("END:VCALENDAR");
  return `${lines.map(foldIcsLine).join("\r\n")}\r\n`;
}

export function calendarFileName(request = {}, result = {}) {
  const destination = String(request?.destination || result?.draft?.city || "trip").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "trip";
  return `${destination}-plan.ics`;
}

export function downloadTextFile(filename, text, mime = "text/plain") {
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return;
  const blob = new Blob([text], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function copyTextToClipboard(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  return new Promise((resolve, reject) => {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try {
      resolve(document.execCommand("copy"));
    } catch (error) {
      reject(error);
    } finally {
      area.remove();
    }
  });
}
