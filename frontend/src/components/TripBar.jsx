import { CalendarDays, Pencil, Plus } from "lucide-react";
import { formatDate, formatInr } from "../format.js";

function capitalise(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
}

function formatTripDates(request = {}, draft = null) {
  const dayDates = (draft?.days || [])
    .map((day) => day.date)
    .filter(Boolean)
    .sort();
  if (dayDates.length > 1) return `${formatDate(dayDates[0])} – ${formatDate(dayDates[dayDates.length - 1])}`;
  if (dayDates.length === 1) return formatDate(dayDates[0]);
  if (request.start_date) return formatDate(request.start_date);
  return "Flexible dates";
}

function preferenceChips(request = {}, avoid = []) {
  const chips = [];
  for (const interest of request.interests || []) {
    const label = String(interest || "")
      .replace(/_/g, " ")
      .replace(/\b\w/g, (letter) => letter.toUpperCase());
    if (label && !chips.includes(label)) chips.push(label);
  }
  if (request.diet === "vegetarian") chips.push("Vegetarian");
  if (request.with_children) chips.push("Family-friendly");
  if (avoid.length > 0) chips.push(`Avoiding ${avoid.length}`);
  return chips;
}

export default function TripBar({
  request = {},
  draft = null,
  avoid = [],
  onEdit,
  onNewTrip,
  editButtonRef,
  extraActions = null,
}) {
  const dayCount = request.days ?? draft?.days?.length;
  const chips = preferenceChips(request, avoid);

  return (
    <section
      aria-label="Current trip summary"
      className="no-print rounded-card border border-border bg-surface p-4 shadow-1"
    >
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-small text-text">
            {request.destination && (
              <span className="font-semibold">{request.destination}</span>
            )}
            <span className="inline-flex items-center gap-1.5 text-text-muted">
              <CalendarDays aria-hidden="true" className="size-4" />
              {formatTripDates(request, draft)}
            </span>
            {dayCount != null && (
              <span className="text-text-muted">{dayCount} {dayCount === 1 ? "day" : "days"}</span>
            )}
            {request.budget != null && (
              <span className="tabular-nums text-text-muted">{formatInr(request.budget)}</span>
            )}
            {request.style && (
              <span className="text-text-muted">{capitalise(request.style)}</span>
            )}
          </div>
          {chips.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {chips.map((chip) => (
                <span key={chip} className="rounded-pill bg-bg px-3 py-1 text-caption text-text-muted">
                  {chip}
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {extraActions}
          <button
            ref={editButtonRef}
            type="button"
            onClick={onEdit}
            className="inline-flex min-h-11 items-center gap-2 rounded-control border border-border-strong bg-surface px-4 text-small font-semibold text-text hover:bg-surface-muted"
          >
            <Pencil aria-hidden="true" className="size-4" />
            Edit trip
          </button>
          <button
            type="button"
            onClick={onNewTrip}
            className="inline-flex min-h-11 items-center gap-2 rounded-control border border-border-strong bg-surface px-4 text-small font-semibold text-text hover:bg-surface-muted"
          >
            <Plus aria-hidden="true" className="size-4" />
            New trip
          </button>
        </div>
      </div>
    </section>
  );
}
