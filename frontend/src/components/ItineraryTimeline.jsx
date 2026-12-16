import { useEffect, useState } from "react";
import { CalendarDays, ChevronDown, CloudRain, ExternalLink, Info, MapPin, Repeat, Sun, Thermometer, TriangleAlert } from "lucide-react";
import { formatDate, formatInr, formatStopCost, guideQuote, plainLanguage, visibleArea, visibleStopNote } from "../format.js";

const SLOTS = { morning: "Morning", afternoon: "Afternoon", evening: "Evening" };
const VIEW_KEY = "cairn_timeline_view";
const DENSITY_KEY = "cairn_timeline_density";
const formatTimeSlot = (slot) => SLOTS[slot] || slot || "Any time";

function formatDuration(minutes) {
  if (minutes === null || minutes === undefined) return "Time unavailable";
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return hours ? `${hours}h ${remainder}m` : `${remainder}m`;
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function WeatherGlyph({ rainy }) {
  const Icon = rainy ? CloudRain : Sun;
  return <Icon aria-hidden="true" className={`size-5 shrink-0 ${rainy ? "text-primary" : "text-warning"}`} />;
}

function WeatherSummary({ weather }) {
  if (!weather || !Number.isFinite(weather.temp_max_c) || !Number.isFinite(weather.temp_min_c) || !Number.isFinite(weather.precip_mm)) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-small text-text-muted">
      <span className="inline-flex items-center gap-1.5" aria-label={weather.rainy ? "Rain likely" : weather.precip_mm > 0 ? "Some rain" : "Dry"}><WeatherGlyph rainy={weather.rainy || weather.precip_mm > 0} />{weather.rainy ? "Rain likely" : weather.precip_mm > 0 ? "Some rain" : "Dry"}</span>
      <span className="inline-flex items-center gap-1.5" aria-label={`Temperature ${weather.temp_min_c} to ${weather.temp_max_c} degrees Celsius`}><Thermometer aria-hidden="true" className="size-4" />{weather.temp_min_c} to {weather.temp_max_c} °C</span>
      <span aria-label={`Rainfall ${weather.precip_mm} millimetres`}>{weather.precip_mm} mm rain</span>
    </div>
  );
}

function StopGuide({ stop }) {
  const source = stop.sources?.[0];
  const href = source ? safeUrl(source.source_url) : null;
  const unsupported = stop.unverified === true || !source;
  if (unsupported) {
    return (
      <p className="mt-4 flex items-start gap-2 rounded-control bg-warning-soft p-3 text-small text-warning">
        <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
        Not in our guides: double-check this one.
      </p>
    );
  }
  const guideName = source.source_name || "Wikivoyage";
  const guideLink = href ? (
    <a href={href} target="_blank" rel="noopener noreferrer" aria-label={`${guideName} travel guide (opens in a new tab)`} className="mt-2 inline-flex items-center gap-1.5 text-caption font-semibold text-primary underline underline-offset-2 hover:text-primary-hover">
      {guideName}
      <ExternalLink aria-hidden="true" className="size-4" />
    </a>
  ) : (
    <p className="mt-2 text-caption text-text-muted">{guideName} travel guide.</p>
  );
  if (!stop.excerpt) return <div className="mt-4">{guideLink}</div>;
  return (
    <figure className="mt-4">
      <blockquote className="line-clamp-2 border-l-2 border-primary pl-3 text-small text-text-muted">{plainLanguage(guideQuote(stop.excerpt))}</blockquote>
      {guideLink}
    </figure>
  );
}

function StopCard({ stop, index, swapping, onSwap, destination, defaultOpen = true }) {
  const [open, setOpen] = useState(defaultOpen);
  useEffect(() => setOpen(defaultOpen), [defaultOpen]);
  const area = visibleArea(stop.area, destination);
  const note = visibleStopNote(stop.notes);
  const unsupported = stop.unverified === true || !(stop.sources || []).length;
  return (
    <article aria-label={stop.name} className="animate-enter flex h-full flex-col rounded-card bg-surface p-4 shadow-1 motion-reduce:animate-fade sm:p-6">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-caption font-semibold uppercase tracking-wide text-text-muted">{formatTimeSlot(stop.time_slot)}</p>
          <h4 className="mt-1 break-words text-h3">{stop.name}</h4>
          {area && <p className="mt-1 break-words text-small text-text-muted">{area}</p>}
        </div>
        <div className="shrink-0 text-right text-small">
          <p className="tabular-nums">{formatDuration(stop.duration_minutes)}</p>
          <p className="tabular-nums text-text-muted">{formatStopCost(stop.est_cost_inr)}</p>
        </div>
        <button type="button" aria-expanded={open} aria-label={`${open ? "Collapse" : "Expand"} ${stop.name}`} onClick={() => setOpen((value) => !value)} className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-control border border-border-strong bg-surface text-text hover:bg-surface-muted">
          <ChevronDown aria-hidden="true" className={`size-5 transition-transform ${open ? "rotate-180" : ""}`} />
        </button>
      </div>

      {stop.reasons?.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {stop.reasons.map((reason) => <span key={reason} className="rounded-pill bg-primary-soft px-3 py-1 text-caption text-primary">{reason}</span>)}
        </div>
      )}
      {unsupported && !open && (
        <p className="mt-3 flex items-start gap-2 rounded-control bg-warning-soft p-3 text-small text-warning">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          Not in our guides: double-check this one.
        </p>
      )}
      {open && (
        <>
          <StopGuide stop={stop} />
          {note && <p className="mt-4 text-small text-text-muted">{plainLanguage(note)}</p>}
          {onSwap && (
            <button type="button" disabled={swapping} onClick={() => onSwap(stop.name)} aria-label={`Swap ${stop.name} for another place`} className="mt-5 inline-flex min-h-11 items-center gap-2 self-start rounded-control border border-border-strong bg-surface px-4 text-small font-semibold text-text hover:bg-surface-muted disabled:cursor-wait disabled:opacity-60">
              <Repeat aria-hidden="true" className="size-4" />Swap
            </button>
          )}
        </>
      )}
    </article>
  );
}

function dayLoad(activeMinutes, targetMinutes) {
  const target = Number.isFinite(targetMinutes) && targetMinutes > 0 ? targetMinutes : 420;
  const ratio = activeMinutes / target;
  const label = ratio < 0.6 ? "Light day" : ratio > 1.2 ? "Full day" : "Balanced";
  return { label, percent: Math.min(100, Math.round(ratio * 100)) };
}

function DaySection({ day, swapping, onSwap, destination, defaultOpen = true, paceTargetMinutes = 420 }) {
  const stops = day.stops || [];
  const activeMinutes = stops.reduce((total, stop) => total + (Number(stop.duration_minutes) || 0), 0);
  const load = dayLoad(activeMinutes, paceTargetMinutes);
  return (
    <section id={`day-${day.day}`} aria-labelledby={`day-${day.day}-heading`} className="scroll-mt-24">
      <div className="flex min-h-14 flex-wrap items-baseline gap-x-4 gap-y-2">
        <h3 id={`day-${day.day}-heading`} className="flex items-center gap-2 text-h2-phone sm:text-h2">
          <MapPin aria-hidden="true" className="size-6 text-primary" />Day {day.day}
        </h3>
        {day.date && <p className="flex items-center gap-1.5 text-small text-text-muted"><CalendarDays aria-hidden="true" className="size-4" />{formatDate(day.date)}</p>}
        <p className="text-small text-text-muted">{stops.length} {stops.length === 1 ? "stop" : "stops"}, {formatDuration(activeMinutes)}</p>
        <span className="inline-flex items-center gap-2 text-caption font-semibold text-text-muted" aria-label={`${load.label}, ${load.percent}% of pace target`}>
          {load.label}
          <span aria-hidden="true" className="h-1.5 w-20 overflow-hidden rounded-pill bg-surface-muted"><span className="block h-full rounded-pill bg-primary" style={{ width: `${load.percent}%` }} /></span>
        </span>
      </div>
      {day.weather && (
        <div role="group" aria-label={`Weather for day ${day.day}`} className="mt-3 rounded-control bg-surface p-4">
          <WeatherSummary weather={day.weather} />
          {day.weather_note && <p className="mt-2 text-small text-text-muted">{plainLanguage(day.weather_note)}</p>}
        </div>
      )}
      {!day.weather && day.weather_note && <p className="mt-3 text-small text-text-muted">{plainLanguage(day.weather_note)}</p>}
      {stops.length ? (
        <>
          <ol className="relative mt-6 space-y-4 border-l-2 border-border pl-5 sm:pl-6">
            {stops.map((stop, index) => (
              <li key={`${day.day}-${index}`} className="relative">
                <span aria-label={`Stop ${index + 1}`} className="absolute -left-[2.15rem] top-5 inline-flex size-7 items-center justify-center rounded-pill bg-primary text-caption font-semibold text-on-primary sm:-left-[2.4rem]">{index + 1}</span>
                <StopCard stop={stop} index={index} swapping={swapping} onSwap={onSwap} destination={destination} defaultOpen={defaultOpen} />
              </li>
            ))}
          </ol>
          {!stops.some((stop) => stop.time_slot === "evening") && (
            <p className="mt-4 text-small text-text-muted">Evening: free time</p>
          )}
        </>
      ) : (
        <p className="mt-4 rounded-control bg-surface p-4 text-small text-text-muted">No stops were included for this day.</p>
      )}
    </section>
  );
}

function readChoice(key, fallback) {
  try {
    const value = window.localStorage.getItem(key);
    return value || fallback;
  } catch {
    return fallback;
  }
}

function writeChoice(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Timeline preferences are optional when storage is unavailable.
  }
}

function TimelineControls({ view, density, expandedAll, daysCount, onView, onDensity, onExpandAll, onCollapseAll }) {
  const button = (active) => `inline-flex min-h-11 items-center rounded-control border px-3 text-caption font-semibold ${active ? "border-primary bg-primary-soft text-primary" : "border-border-strong bg-surface text-text hover:bg-surface-muted"}`;
  return (
    <div className="mb-6 flex flex-wrap items-center gap-2" aria-label="Timeline view controls">
      {daysCount > 1 && (
        <div role="group" aria-label="Day view" className="flex flex-wrap gap-1">
          <button type="button" aria-pressed={view === "day"} onClick={() => onView("day")} className={button(view === "day")}>By day</button>
          <button type="button" aria-pressed={view === "all"} onClick={() => onView("all")} className={button(view === "all")}>All days</button>
        </div>
      )}
      <div role="group" aria-label="Density" className="flex flex-wrap gap-1">
        <button type="button" aria-pressed={density === "comfortable"} onClick={() => onDensity("comfortable")} className={button(density === "comfortable")}>Comfortable</button>
        <button type="button" aria-pressed={density === "compact"} onClick={() => onDensity("compact")} className={button(density === "compact")}>Compact</button>
      </div>
      <button type="button" onClick={expandedAll ? onCollapseAll : onExpandAll} className="inline-flex min-h-11 items-center rounded-control border border-border-strong bg-surface px-3 text-caption font-semibold text-text hover:bg-surface-muted">
        {expandedAll ? "Collapse all" : "Expand all"}
      </button>
    </div>
  );
}

export default function ItineraryTimeline({ draft, status = "idle", unresolved = [], costsAreEstimates = false, onSwap, swapping = false, selectedDay, onSelectDay, paceTargetMinutes = 420 }) {
  const [internalDay, setInternalDay] = useState(draft?.days?.[0]?.day);
  const [view, setView] = useState(() => readChoice(VIEW_KEY, "day"));
  const [density, setDensity] = useState(() => readChoice(DENSITY_KEY, ""));
  const [expandedAll, setExpandedAll] = useState(false);
  const activeDay = selectedDay ?? internalDay ?? draft?.days?.[0]?.day;
  const defaultDensity = view === "all" ? "compact" : "comfortable";
  const resolvedDensity = density === "compact" || density === "comfortable" ? density : defaultDensity;
  const defaultOpen = expandedAll || resolvedDensity === "comfortable";

  if (!draft) {
    if (status === "planning") {
      return (
        <section aria-label="Loading itinerary" aria-busy="true" className="space-y-6">
          <span className="sr-only">Building your day-by-day plan…</span>
          <div aria-hidden="true" className="rounded-card bg-surface p-6 shadow-1">
            <div className="h-6 w-40 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
            <div className="mt-4 h-4 w-3/4 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
            <div className="mt-2 h-4 w-1/2 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
          </div>
          {[0, 1, 2].map((card) => (
            <div key={card} aria-hidden="true" className="rounded-card bg-surface p-6 shadow-1">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0 flex-1 space-y-3">
                  <div className="h-5 w-1/3 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
                  <div className="h-4 w-2/3 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
                  <div className="h-4 w-1/2 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
                </div>
                <div className="h-10 w-16 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
              </div>
              <div className="mt-5 h-16 animate-pulse rounded-control bg-surface-muted motion-reduce:animate-none" />
            </div>
          ))}
        </section>
      );
    }
    if (status === "complete" || unresolved.length) return <section aria-labelledby="timeline-heading" className="rounded-card bg-surface p-6 shadow-1"><h3 id="timeline-heading" className="text-h3">No itinerary was drafted</h3>{unresolved.length > 0 && <ul className="mt-4 list-disc space-y-2 pl-5 text-small text-text-muted">{unresolved.map((issue, index) => <li key={index}>{plainLanguage(issue)}</li>)}</ul>}</section>;
    return <section className="rounded-card bg-surface p-8 text-center shadow-1" aria-label="Itinerary preview"><p className="flex items-center justify-center gap-2 text-text-muted"><MapPin aria-hidden="true" className="size-5" />Your next trip starts here</p><p className="mt-2 text-small text-text-muted">Describe your trip and press Plan my trip.</p></section>;
  }
  if (!draft.days?.length) return <p role="status" className="rounded-card bg-surface p-6 text-small text-text-muted">No itinerary was drafted</p>;

  const chooseView = (next) => {
    setView(next);
    writeChoice(VIEW_KEY, next);
    if (density !== "compact" && density !== "comfortable") {
      const nextDensity = next === "all" ? "compact" : "comfortable";
      setDensity(nextDensity);
      writeChoice(DENSITY_KEY, nextDensity);
    }
  };
  const chooseDensity = (next) => {
    setDensity(next);
    writeChoice(DENSITY_KEY, next);
  };
  const scrollToDay = (day) => {
    setInternalDay(day.day);
    onSelectDay?.(day.day);
    document.getElementById(`day-${day.day}`)?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  };
  const currentDay = draft.days.find((day) => day.day === activeDay) ?? draft.days[0];

  return (
    <div>
      <TimelineControls
        view={view}
        density={resolvedDensity}
        expandedAll={expandedAll}
        daysCount={draft.days.length}
        onView={chooseView}
        onDensity={chooseDensity}
        onExpandAll={() => setExpandedAll(true)}
        onCollapseAll={() => setExpandedAll(false)}
      />
      {view === "day" && draft.days.length > 1 && (
        <nav aria-label="Trip days" className="sticky top-0 z-10 -mx-4 mb-6 border-b border-border bg-bg/95 px-4 py-2 backdrop-blur sm:-mx-6 sm:px-6">
          <div className="flex flex-wrap gap-2">
            {draft.days.map((day) => (
              <button key={day.day} type="button" onClick={() => scrollToDay(day)} aria-current={activeDay === day.day ? "true" : undefined} className={`inline-flex min-h-11 shrink-0 items-center rounded-control border px-4 text-small font-semibold transition-colors duration-(--duration-press) ease-standard ${activeDay === day.day ? "border-primary bg-primary-soft text-primary" : "border-border-strong bg-surface text-text hover:bg-surface-muted"}`}>
                Day {day.day}{day.date ? ` · ${formatDate(day.date)}` : ""}
              </button>
            ))}
          </div>
        </nav>
      )}
      {view === "all" ? (
        <div className="grid gap-6 [grid-template-columns:repeat(auto-fit,minmax(260px,1fr))]">
          {draft.days.map((day) => <DaySection key={day.day} day={day} swapping={swapping} onSwap={onSwap} destination={draft.city} defaultOpen={defaultOpen} paceTargetMinutes={paceTargetMinutes} />)}
        </div>
      ) : (
        <div className="space-y-12">
          <DaySection day={currentDay} swapping={swapping} onSwap={onSwap} destination={draft.city} defaultOpen={defaultOpen} paceTargetMinutes={paceTargetMinutes} />
        </div>
      )}
      <div className="mt-8 flex flex-wrap items-baseline justify-between gap-3 rounded-card bg-surface p-4 shadow-1 sm:p-6">
        <p className="text-h3 tabular-nums">{formatInr(draft.total_est_cost_inr)} <span className="text-small font-normal text-text-muted">estimate</span></p>
        {costsAreEstimates && <p className="text-small text-text-muted">Costs are estimates.</p>}
      </div>
      {draft.assumptions?.length > 0 && (
        <section aria-labelledby="assumptions-heading" className="mt-8">
          <h3 id="assumptions-heading" className="text-h3">Planning notes</h3>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-small text-text-muted">{draft.assumptions.map((assumption, index) => <li key={index}>{plainLanguage(assumption)}</li>)}</ul>
        </section>
      )}
      {unresolved.length > 0 && (
        <section aria-labelledby="unresolved-heading" className="mt-8 rounded-card border border-warning bg-warning-soft p-5">
          <h3 id="unresolved-heading" className="flex items-center gap-2 text-h3"><TriangleAlert aria-hidden="true" className="size-5 text-warning" />Still to check</h3>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-small text-warning">{unresolved.map((issue, index) => <li key={index}>{plainLanguage(issue)}</li>)}</ul>
        </section>
      )}
    </div>
  );
}
