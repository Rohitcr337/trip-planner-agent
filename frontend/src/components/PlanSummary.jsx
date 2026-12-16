import { CalendarDays, TriangleAlert } from "lucide-react";
import { formatDate, formatInr, plainLanguage, weatherUnavailableReason } from "../format.js";
import SavePlanActions from "./SavePlanActions.jsx";
import ShareMenu from "./ShareMenu.jsx";
import PreviewChip from "./PreviewChip.jsx";

function label(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
}

function dateRange(request = {}) {
  const dates = (request?.draft?.days || request?.days_preview || [])
    .map((day) => day.date)
    .filter(Boolean)
    .sort();
  if (dates.length) return `${formatDate(dates[0])} – ${formatDate(dates[dates.length - 1])}`;
  if (request.start_date && request.end_date) return `${formatDate(request.start_date)} – ${formatDate(request.end_date)}`;
  return "Dates not set";
}

function interestChip(value) {
  return String(value || "").replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function preferenceChips(request = {}) {
  const chips = [];
  const interest = interestChip(request.interests?.[0]);
  if (interest) chips.push(interest);
  if (request.diet === "vegetarian") chips.push("Vegetarian");
  if (request.with_children) chips.push("Family-friendly");
  if (request.style) chips.push(label(request.style));
  if (request.avoid?.length) chips.push(`Avoiding ${request.avoid.length} place${request.avoid.length === 1 ? "" : "s"}`);
  return chips;
}

function budgetStatus(breakdown = {}) {
  const { estimate_inr: estimate, budget_inr: budget, complete = false } = breakdown;
  if (!complete || estimate == null || budget == null || budget <= 0) return null;
  const difference = estimate - budget;
  if (difference <= 0) return { label: "Fits your budget", tone: "good" };
  if (difference <= budget * 0.15) return { label: "Close to your budget", tone: "warn" };
  return { label: `Over budget by ${formatInr(difference)}`, tone: "bad" };
}

function weatherLine(result, request = {}) {
  const forecast = result?.draft?.days?.find((day) => day.weather)?.weather;
  if (forecast) {
    return [
      forecast.temp_max_c != null ? `${forecast.temp_max_c}° / ${forecast.temp_min_c ?? "—"}°` : null,
      forecast.precip_mm != null ? `${forecast.precip_mm} mm rain` : null,
    ].filter(Boolean).join(" · ");
  }
  return "";
}

function unsupportedStopCount(result) {
  return (result?.draft?.days || []).reduce((total, day) => total + (day.stops || []).filter((stop) => stop.unverified === true || !(stop.sources || []).length).length, 0);
}

function plainNotice(value) {
  const notice = String(value || "");
  if (/little guide material/i.test(notice)) return "Little guide material was found for this request, so some places may not be in our guides.";
  return plainLanguage(notice);
}

function headsUpItems(request = {}, result = null) {
  const items = [];
  const breakdown = result?.cost_breakdown || {};
  const { estimate_inr: estimate, budget_inr: budget, complete = false } = breakdown;
  if (complete && Number.isFinite(estimate) && Number.isFinite(budget) && budget > 0 && estimate > budget) {
    items.push(`Over budget by ${formatInr(estimate - budget)}`);
  }
  const unsupported = unsupportedStopCount(result);
  if (unsupported > 0) items.push(`${unsupported} ${unsupported === 1 ? "stop is" : "stops are"} not in our guides`);
  if (request.start_date && result?.weather_status?.available === false) {
    items.push(weatherUnavailableReason(result.weather_status));
  }
  const assumptions = (result?.draft?.assumptions || []).filter((note) => /vegetarian|preference|children|diet/i.test(String(note)));
  const failedPreference = (result?.checks || []).find((check) => check.name === "preferences" && check.passed === false);
  if (failedPreference) items.push(plainLanguage(failedPreference.reason));
  assumptions.forEach((note) => items.push(plainLanguage(note)));
  (result?.unresolved || []).forEach((issue) => items.push(plainLanguage(issue)));
  if (result?.notice) items.push(plainNotice(result.notice));
  if (result?.multi_agent?.agent_status === "fallback") {
    items.push("Team review could not finish, so we used standard planning.");
  }
  if (result?.short_days === true) {
    items.push("Some days have fewer stops than your pace suggests because our guides have limited content here.");
  }
  return [...new Set(items.filter(Boolean))];
}

function teamReviewed(result) {
  return result?.multi_agent?.mode === "multi_agent" && result.multi_agent.agent_status !== "fallback";
}

export default function PlanSummary({ request = {}, result = null, formChanged = false, readOnly = false }) {
  const breakdown = result?.cost_breakdown || {};
  const estimate = breakdown.estimate_inr;
  const budget = breakdown.budget_inr;
  const days = result?.draft?.days || [];
  const chips = preferenceChips(request);
  const status = budgetStatus(breakdown);
  const weather = weatherLine(result, request);
  const headsUp = headsUpItems(request, result);

  return (
    <section aria-label="Plan summary" className="animate-enter overflow-hidden rounded-card bg-surface shadow-1">
      <div className="p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <h2 id={readOnly ? undefined : "results-heading"} className="break-words text-display-phone text-text sm:text-h1">{result?.draft?.city || request.destination || "Your trip"}</h2>
              {result?.demo === true && <PreviewChip />}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-small text-text-muted">
              <span className="inline-flex items-center gap-1.5"><CalendarDays size={15} aria-hidden="true" />{days.length || request.days || "—"} days</span>
              <span>{dateRange(result?.draft ? { ...request, draft: result.draft } : request)}</span>
            </div>
            {(chips.length > 0 || teamReviewed(result)) && (
              <div className="mt-3 flex flex-wrap gap-2">
                {chips.map((chip) => <span key={chip} className="rounded-pill bg-bg px-3 py-1 text-caption text-text-muted">{chip}</span>)}
                {teamReviewed(result) && <span className="rounded-pill bg-primary-soft px-3 py-1 text-caption font-semibold text-primary">Reviewed for budget and routes</span>}
              </div>
            )}
          </div>
        </div>

        {weather && <p className="mt-4 text-small text-text-muted">{weather}</p>}
        {headsUp.length > 0 && (
          <div className="mt-5 rounded-control border border-warning bg-warning-soft p-4" role="note">
            <p className="text-small font-semibold text-warning">Heads-up</p>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-small text-warning">
              {headsUp.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        )}
        <div className="mt-5 grid gap-4 border-t border-border pt-5 sm:grid-cols-2">
          <div>
            <p className="text-caption text-text-muted">Estimated trip cost</p>
            <p className="mt-1 text-h2 text-text">{estimate != null ? formatInr(estimate) : "Estimate unavailable"}</p>
          </div>
          <div>
            <p className="text-caption text-text-muted">Budget</p>
            <p className="mt-1 text-h2 text-text">{budget != null ? formatInr(budget) : "Not set"}</p>
            {status && <p className={`mt-1 text-small font-semibold ${status.tone === "good" ? "text-success" : status.tone === "warn" ? "text-warning" : "text-danger"}`}>{status.label}</p>}
            {breakdown.complete === false && <p className="mt-1 text-caption text-text-muted">Some costs are missing.</p>}
          </div>
        </div>
        {breakdown.complete && (
          <dl className="mt-4 grid grid-cols-3 gap-3 text-small">
            <div><dt className="text-text-muted">Stops</dt><dd className="mt-1 font-semibold text-text">{formatInr(breakdown.stops_inr || 0)}</dd></div>
            <div><dt className="text-text-muted">Travel & meals</dt><dd className="mt-1 font-semibold text-text">{formatInr(breakdown.transport_meals_inr || 0)}</dd></div>
            <div><dt className="text-text-muted">Stay</dt><dd className="mt-1 font-semibold text-text">{formatInr(breakdown.stay_inr || 0)}</dd></div>
          </dl>
        )}
        {!readOnly && result?.draft && (
          <div className="mt-6 flex flex-col gap-3 border-t border-border pt-5 sm:flex-row sm:items-center sm:justify-between">
            <SavePlanActions request={request} result={result} formChanged={formChanged} />
            {result.draft.days?.length > 0 && <ShareMenu plan={result} />}
          </div>
        )}
      </div>
      <div className="print-only border-t border-border px-5 py-4 text-caption text-text-muted sm:px-6">
        <p>Travel text from Wikivoyage (CC BY-SA). Map © OpenStreetMap contributors. Weather by Open-Meteo. Costs are estimates.</p>
        <p className="mt-1">Printed {new Date().toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}</p>
      </div>
    </section>
  );
}
