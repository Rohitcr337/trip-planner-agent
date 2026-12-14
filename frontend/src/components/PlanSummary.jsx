import { CalendarDays, Users } from "lucide-react";
import { formatDate, formatInr, plainLanguage } from "../format.js";
import SavePlanActions from "./SavePlanActions.jsx";
import ShareMenu from "./ShareMenu.jsx";

function budgetStatus(estimate, budget, complete) {
  if (!complete || budget === null || budget === undefined || !(budget > 0)) return null;
  const difference = estimate - budget;
  if (difference <= 0) {
    const margin = budget - estimate;
    return { label: margin <= budget * 0.15 ? "Close to your budget" : "Fits your budget", fraction: Math.min(estimate / budget, 1), over: false };
  }
  return { label: `Over budget by INR ${Math.round(difference).toLocaleString("en-IN")}`, fraction: 1, over: true };
}

function preferenceChips(request = {}) {
  const chips = [];
  if (request.diet === "vegetarian") chips.push("Vegetarian food");
  if (request.with_children) chips.push("Good with children");
  if (request.avoid?.length) chips.push(`Avoiding ${request.avoid.join(", ")}`);
  if (request.style) chips.push(request.style === "packed" ? "See more each day" : "A relaxed pace");
  return chips;
}

function weatherLine(result) {
  const days = result?.draft?.days || [];
  const forecast = days.find((day) => day.weather)?.weather;
  if (forecast) {
    const condition = forecast.rainy ? "Rain likely" : forecast.precip_mm > 0 ? "Some rain" : "Dry";
    return `${condition} · ${forecast.temp_min_c}–${forecast.temp_max_c} °C · ${forecast.precip_mm} mm`;
  }
  if (result?.weather_status?.available === false && result.weather_status.reason) {
    return plainLanguage(result.weather_status.reason);
  }
  return result?.weather_status?.available ? "Weather forecast included." : "";
}

export default function PlanSummary({ request = {}, result = null, formChanged = false, onPlanDetails }) {
  const breakdown = result?.cost_breakdown || {};
  const complete = breakdown.complete === true;
  const estimate = complete ? breakdown.estimate_inr : breakdown.stops_inr;
  const budget = breakdown.budget_inr;
  const status = budgetStatus(estimate, budget, complete);
  const days = result?.draft?.days || [];
  const firstDate = days.find((day) => day.date)?.date;
  const lastDate = [...days].reverse().find((day) => day.date)?.date;
  const chips = preferenceChips(request);
  const weather = weatherLine(result);
  const rows = [
    ["Stops", breakdown.stops_inr],
    ["Travel and meals", breakdown.transport_meals_inr],
    ["Stay", breakdown.stay_inr],
  ];

  return (
    <section aria-label="Plan summary" className="animate-enter rounded-card bg-surface p-4 shadow-1 motion-reduce:animate-fade sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="flex items-center gap-2 text-small font-semibold text-text-muted"><CalendarDays aria-hidden="true" className="size-4" />{days.length || request.days || 0} {days.length === 1 ? "day" : "days"}{firstDate && lastDate ? ` · ${formatDate(firstDate)}${firstDate !== lastDate ? ` – ${formatDate(lastDate)}` : ""}` : ""}</p>
          {chips.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {chips.map((chip) => <span key={chip} className="rounded-pill bg-primary-soft px-3 py-1 text-caption text-primary">{chip}</span>)}
            </div>
          )}
        </div>
        {weather && <p className="max-w-xs text-right text-small text-text-muted">{weather}</p>}
      </div>

      <div className="mt-6">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <p className="text-h3 tabular-nums">{formatInr(estimate)} <span className="text-small font-normal text-text-muted">{complete ? "whole trip, per person" : "stops only"}</span></p>
          {budget !== null && budget !== undefined && <p className="text-small text-text-muted">{formatInr(budget)} budget</p>}
        </div>
        {status ? (
          <>
            <div aria-hidden="true" className="mt-3 h-3 overflow-hidden rounded-pill bg-surface-muted">
              <div className={`h-full rounded-pill ${status.over ? "bg-danger" : status.label === "Close to your budget" ? "bg-warning" : "bg-success"}`} style={{ width: `${Math.max(status.fraction * 100, 4)}%` }} />
            </div>
            <p className={`mt-3 text-small font-semibold ${status.over ? "text-danger" : status.label === "Close to your budget" ? "text-warning" : "text-success"}`}>{status.label}</p>
          </>
        ) : (
          <p className="mt-3 text-small text-text-muted">The full trip estimate is unavailable, so this covers stops only.</p>
        )}
        <dl className="mt-5 grid gap-x-8 gap-y-3 border-t border-border pt-4 text-small sm:grid-cols-2">
          {rows.map(([name, amount]) => (
            <div key={name} className="flex items-baseline justify-between gap-3">
              <dt className="text-text-muted">{name}</dt>
              <dd className="tabular-nums text-text">{amount === null || amount === undefined ? "Unavailable" : formatInr(amount)}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-border pt-5">
        <SavePlanActions request={request} result={result} formChanged={formChanged} bare />
        {result?.draft?.days?.length > 0 && <ShareMenu request={request} result={result} />}
        <button type="button" onClick={onPlanDetails} className="inline-flex min-h-11 items-center rounded-control px-3 text-small font-semibold text-primary underline underline-offset-2 hover:bg-primary-soft">
          Plan details
        </button>
      </div>
      {request.with_children && <p className="mt-4 flex items-center gap-2 text-small text-text-muted"><Users aria-hidden="true" className="size-4" />Family-friendly preferences applied.</p>}
      <div className="print-only mt-6 border-t border-border pt-4 text-small text-text-muted">
        <p>Data credits: Wikivoyage (CC BY-SA), OpenStreetMap contributors, Open-Meteo.</p>
        <p>Printed {new Date().toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}</p>
      </div>
    </section>
  );
}
