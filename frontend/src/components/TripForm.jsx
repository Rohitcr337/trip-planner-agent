import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronDown, CircleAlert } from "lucide-react";
import { fetchOptions, parseTripDescription } from "../api.js";
import { formatDate } from "../format.js";
import { useAuth } from "./AuthProvider.jsx";
import ErrorAlert from "./ErrorAlert.jsx";
import DestinationCombobox from "./DestinationCombobox.jsx";
import Spinner from "./Spinner.jsx";
import { clearStoredPreferences, readStoredPreferences, writeStoredPreferences } from "../preferences.js";

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const FIELD_ORDER = ["destination", "days", "budget", "interests", "style", "startDate"];
const FIELD_LABELS = {
  destination: "Destination",
  days: "Days",
  budget: "Budget",
  interests: "Interests",
  style: "Pace",
  startDate: "Start date",
};

const inputBase =
  "block min-h-11 w-full rounded-control border bg-surface px-3 text-body text-text transition-colors duration-(--duration-press) ease-standard hover:border-text focus:border-primary disabled:cursor-not-allowed disabled:border-border disabled:bg-surface-muted disabled:text-text-muted";

function capitalise(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function uniqueInterests(values) {
  const seen = new Set();
  return values.filter((value) => {
    const key = value.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function parseOtherInterests(text) {
  return String(text || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
}

function isRealDate(text) {
  if (!ISO_DATE.test(text)) return false;
  const parsed = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === text;
}

function destinationNames(options) {
  return options.destinations.map((destination) => destination.name);
}

export function validateTrip(values, options) {
  const errors = {};
  const { min, max } = options.day_range;

  if (!destinationNames(options).includes(values.destination)) errors.destination = "Choose a destination from the list.";

  const daysText = String(values.days ?? "").trim();
  const days = Number(daysText);
  if (!daysText || !Number.isInteger(days) || days < min || days > max) {
    errors.days = `Enter a whole number of days from ${min} to ${max}.`;
  }

  const budgetText = String(values.budget ?? "").trim();
  const budget = Number(budgetText);
  if (!budgetText || !Number.isFinite(budget) || budget <= 0) {
    errors.budget = "Enter a budget in INR that is more than 0.";
  }

  const interests = uniqueInterests([...values.interests, ...parseOtherInterests(values.otherInterests)]);
  if (!interests.length) errors.interests = "Choose at least one interest or type your own.";

  if (!options.styles.includes(values.style)) errors.style = "Choose a pace.";

  const dateText = String(values.startDate ?? "").trim();
  if (dateText && !isRealDate(dateText)) errors.startDate = "Enter a real date, or leave it empty.";

  if (Object.keys(errors).length) return { errors, request: null };
  return {
    errors,
    request: {
      destination: values.destination,
      days,
      budget,
      interests,
      style: values.style,
      start_date: dateText || null,
      with_children: values.withChildren === true,
      diet: values.diet === "vegetarian" ? "vegetarian" : "any",
      ...(values.planningMode === "multi_agent" ? { mode: "multi_agent" } : {}),
    },
  };
}

function addIsoDays(isoDate, deltaDays) {
  if (!isoDate || !ISO_DATE.test(isoDate)) return "";
  const parsed = new Date(`${isoDate}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return "";
  parsed.setUTCDate(parsed.getUTCDate() + deltaDays);
  return parsed.toISOString().slice(0, 10);
}

function valuesFromRequest(request, options) {
  if (!request) return null;
  const interests = Array.isArray(request.interests) ? request.interests : [];
  const selected = interests.filter((item) => (options.interest_suggestions || []).includes(item));
  const custom = interests.filter((item) => !(options.interest_suggestions || []).includes(item));
  return {
    ...initialValues(options),
    destination: request.destination || "",
    days: request.days != null ? String(request.days) : initialValues(options).days,
    budget: request.budget != null ? String(request.budget) : "",
    interests: selected,
    otherInterests: custom.join(", "),
    style: options.styles?.includes(request.style) ? request.style : initialValues(options).style,
    startDate: request.start_date || "",
    withChildren: request.with_children === true,
    diet: request.diet === "vegetarian" ? "vegetarian" : "any",
    planningMode: request.mode === "multi_agent" && options.multi_agent_available === true ? "multi_agent" : "workflow",
  };
}

function initialValues(options) {
  const { min, max } = options.day_range;
  return {
    destination: "",
    days: String(Math.min(Math.max(3, min), max)),
    budget: "",
    interests: [],
    otherInterests: "",
    style: options.styles.includes("relaxed") ? "relaxed" : options.styles[0] ?? "",
    startDate: "",
    withChildren: false,
    diet: "any",
    planningMode: "workflow",
  };
}

function FieldMessage({ id, error, hint }) {
  return (
    <>
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-small text-text-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1 flex items-start gap-1.5 text-small text-danger">
          <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}
    </>
  );
}

function describedBy(id, { hint, error }) {
  return [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ") || undefined;
}

function OptionsSkeleton() {
  return (
    <div role="status" className="mt-6 space-y-6">
      <span className="sr-only">Loading trip options</span>
      {[0, 1, 2, 3].map((row) => (
        <div key={row} aria-hidden="true" className="space-y-2">
          <div className="h-4 w-24 animate-pulse rounded-tag bg-surface-muted motion-reduce:animate-none" />
          <div className="h-11 w-full animate-pulse rounded-control bg-surface-muted motion-reduce:animate-none" />
        </div>
      ))}
      <Spinner />
    </div>
  );
}

function GroupHeading({ id, title, helper }) {
  return (
    <div>
      <h3 id={id} className="text-large font-semibold text-text">{title}</h3>
      <p className="mt-1 text-small text-text-muted">{helper}</p>
    </div>
  );
}

function DisclosureButton({ open, controls, onClick, children }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onClick}
      className="inline-flex min-h-11 items-center gap-2 rounded-control px-2 text-small font-semibold text-primary hover:bg-primary-soft"
    >
      {children}
      <ChevronDown aria-hidden="true" className={`size-4 transition-transform duration-(--duration-press) ease-standard motion-reduce:transition-none ${open ? "rotate-180" : ""}`} />
    </button>
  );
}

export default function TripForm({
  onSubmit,
  onRequestChange,
  onAvoidChange,
  onOptionsChange,
  initialRequest = null,
  hasFormChanges = false,
  onUpdatePlan,
  planning = false,
}) {
  const { user, openSignIn } = useAuth();
  const [load, setLoad] = useState({ status: "loading", options: null, message: "" });
  const [values, setValues] = useState(null);
  const [rememberPrefs, setRememberPrefs] = useState(false);
  const [showErrors, setShowErrors] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [description, setDescription] = useState("");
  const [descriptionOpen, setDescriptionOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [parseState, setParseState] = useState({ status: "idle", missing: [], message: "" });
  const summaryRef = useRef(null);
  const loadController = useRef(null);
  const initialRequestRef = useRef(initialRequest);

  const loadOptions = useCallback(async () => {
    loadController.current?.abort();
    const controller = new AbortController();
    loadController.current = controller;
    setLoad({ status: "loading", options: null, message: "" });
    const outcome = await fetchOptions({ signal: controller.signal });
    if (controller.signal.aborted || outcome.aborted) return;
    if (outcome.ok) {
      const stored = readStoredPreferences(outcome.options);
      const seeded = valuesFromRequest(initialRequestRef.current, outcome.options);
      setValues((current) => current ?? { ...initialValues(outcome.options), ...(stored || {}), ...(seeded || {}) });
      setRememberPrefs(stored !== null);
      setLoad({ status: "ready", options: outcome.options, message: "" });
    } else {
      setLoad({ status: "error", options: null, message: outcome.message });
    }
  }, []);

  useEffect(() => {
    loadOptions();
    return () => loadController.current?.abort();
  }, [loadOptions]);

  useEffect(() => {
    if (attempt > 0) summaryRef.current?.focus();
  }, [attempt]);

  useEffect(() => {
    if (load.status === "ready" && load.options) onOptionsChange?.(load.options);
  }, [load.status, load.options, onOptionsChange]);

  useEffect(() => {
    if (values && load.options) {
      onRequestChange?.(validateTrip(values, load.options).request);
    }
  }, [values, load.options, onRequestChange]);

  useEffect(() => {
    if (values && rememberPrefs) writeStoredPreferences(values);
  }, [values, rememberPrefs]);

  if (load.status === "loading") return <OptionsSkeleton />;
  if (load.status === "error") {
    return (
      <div className="mt-6">
        <ErrorAlert title="Trip options are unavailable" message={load.message} onRetry={loadOptions} />
      </div>
    );
  }

  const { options } = load;
  const { errors } = validateTrip(values, options);
  const visibleErrors = showErrors ? errors : {};
  const errorList = FIELD_ORDER.filter((field) => visibleErrors[field]);
  const interestTargetId = options.interest_suggestions.length ? "trip-interest-0" : "trip-interests-other";
  const focusTargets = {
    destination: "trip-destination",
    days: "trip-days",
    budget: "trip-budget",
    interests: interestTargetId,
    style: "trip-style-0",
    startDate: "trip-start-date",
  };

  const update = (field, value) => setValues((current) => ({ ...current, [field]: value }));
  const toggleInterest = (interest) =>
    setValues((current) => ({
      ...current,
      interests: current.interests.includes(interest)
        ? current.interests.filter((item) => item !== interest)
        : [...current.interests, interest],
    }));

  const setRemember = (checked) => {
    setRememberPrefs(checked);
    if (!checked) clearStoredPreferences();
  };

  const clearRemembered = () => {
    clearStoredPreferences();
    setRememberPrefs(false);
    setValues(initialValues(options));
    setShowErrors(false);
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    if (planning) return;
    if (options?.login_required && !user) {
      openSignIn(null, "Sign in to plan with the live model.");
      return;
    }
    const outcome = validateTrip(values, options);
    if (outcome.request) {
      setShowErrors(false);
      onSubmit?.(outcome.request, options);
      return;
    }
    setShowErrors(true);
    setAttempt((count) => count + 1);
  };

  const fillFromDescription = async () => {
    if (!description.trim() || parseState.status === "loading") return;
    setParseState({ status: "loading", missing: [], message: "" });
    const outcome = await parseTripDescription(description.trim());
    if (!outcome.ok) {
      setParseState({ status: "error", missing: [], message: outcome.message || "Trip details could not be read. Please try again." });
      return;
    }
    const proposed = outcome.data?.request || {};
    setValues((current) => {
      if (!current) return current;
      const interests = Array.isArray(proposed.interests) ? proposed.interests : [];
      const selected = interests.filter((value) => options.interest_suggestions.includes(value));
      const custom = interests.filter((value) => !options.interest_suggestions.includes(value));
      return {
        ...current,
        destination: proposed.destination ?? (outcome.data?.message === "That destination isn't available yet" ? "" : current.destination),
        days: proposed.days == null ? current.days : String(proposed.days),
        budget: proposed.budget == null ? current.budget : String(proposed.budget),
        interests: interests.length ? selected : current.interests,
        otherInterests: interests.length ? custom.join(", ") : current.otherInterests,
        style: options.styles.includes(proposed.style) ? proposed.style : current.style,
        startDate: proposed.start_date ?? current.startDate,
        withChildren: proposed.with_children === true ? true : current.withChildren,
        diet: proposed.diet === "vegetarian" ? "vegetarian" : current.diet,
      };
    });
    if (Array.isArray(proposed.avoid)) onAvoidChange?.(proposed.avoid);
    setParseState({
      status: "complete",
      missing: Array.isArray(outcome.data?.missing) ? outcome.data.missing : [],
      message: outcome.data?.message || "Trip details added to the form. Review them before planning.",
    });
  };

  const daysHint = `From ${options.day_range.min} to ${options.day_range.max} days.`;
  const budgetHint = "Total per person, in INR, for the whole trip.";
  const otherHint = "Optional. Separate with commas, for example: street art, cycling.";
  const forecastWindow = options.forecast_window;
  const parsedDays = Math.min(
    options.day_range.max,
    Math.max(options.day_range.min, Number.parseInt(values.days, 10) || options.day_range.min),
  );
  const rawMaxStart = forecastWindow?.end ? addIsoDays(forecastWindow.end, -(parsedDays - 1)) : "";
  const maxStartDate = forecastWindow?.start && rawMaxStart && rawMaxStart < forecastWindow.start
    ? forecastWindow.start
    : rawMaxStart || forecastWindow?.end;
  const tripEndDate = values.startDate ? addIsoDays(values.startDate, parsedDays - 1) : "";
  const dateOutsideForecast = Boolean(
    values.startDate && forecastWindow &&
    (values.startDate < forecastWindow.start || (tripEndDate && tripEndDate > forecastWindow.end))
  );
  const dateHint = forecastWindow?.end
    ? `Forecast covers trips that end by ${formatDate(forecastWindow.end)}${parsedDays > 1 && maxStartDate ? ` (start by ${formatDate(maxStartDate)} for ${parsedDays} days).` : "."}`
    : "Forecast covers trips that end within the next 16 days.";
  const advancedAvailable = options.multi_agent_available === true;

  return (
    <form noValidate onSubmit={handleSubmit} className="mt-6" aria-describedby={errorList.length ? "trip-errors-title" : undefined}>
      {errorList.length > 0 && (
        <div
          ref={summaryRef}
          tabIndex={-1}
          role="alert"
          aria-labelledby="trip-errors-title"
          className="mb-6 rounded-control border border-danger bg-danger-soft p-4 text-danger"
        >
          <p id="trip-errors-title" className="flex items-center gap-2 font-semibold">
            <CircleAlert aria-hidden="true" className="size-5 shrink-0" />
            {errorList.length === 1
              ? "There is 1 problem with your trip details"
              : `There are ${errorList.length} problems with your trip details`}
          </p>
          <ul className="mt-2 list-disc space-y-1 pl-7 text-small">
            {errorList.map((field) => (
              <li key={field}>
                <a
                  href={`#${focusTargets[field]}`}
                  onClick={(event) => {
                    event.preventDefault();
                    document.getElementById(focusTargets[field])?.focus();
                  }}
                  className="inline-flex min-h-11 items-center underline underline-offset-2 hover:no-underline"
                >
                  {FIELD_LABELS[field]}: {visibleErrors[field]}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}

      <fieldset disabled={planning} className="min-w-0 space-y-6">
        <div>
          <DisclosureButton open={descriptionOpen} controls="trip-description-panel" onClick={() => setDescriptionOpen((open) => !open)}>
            Describe your trip
          </DisclosureButton>
          {descriptionOpen && (
            <section id="trip-description-panel" aria-labelledby="describe-trip-heading" className="mt-2 rounded-control border border-border-strong bg-surface-muted p-4">
              <h3 id="describe-trip-heading" className="sr-only">Describe your trip</h3>
              <label htmlFor="trip-description" className="sr-only">Describe your trip</label>
              <textarea
                id="trip-description"
                maxLength={500}
                rows={3}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="Tell us how long, your budget and what you enjoy"
                aria-describedby="trip-description-hint"
                className={`${inputBase} min-h-24 resize-y border-border-strong py-3`}
              />
              <p id="trip-description-hint" className="mt-1 text-small text-text-muted">Up to 500 characters. This only fills the form for you to review.</p>
              <button
                type="button"
                disabled={!description.trim() || parseState.status === "loading"}
                onClick={fillFromDescription}
                className="mt-3 inline-flex min-h-11 items-center justify-center rounded-control border border-primary px-4 text-small font-semibold text-primary hover:bg-primary-soft disabled:cursor-not-allowed disabled:opacity-60"
              >
                {parseState.status === "loading" ? "Reading description…" : "Fill the form"}
              </button>
              {parseState.status === "error" && <p role="alert" className="mt-2 text-small text-danger">{parseState.message}</p>}
              {parseState.status === "complete" && (
                <p role="status" className="mt-2 text-small text-text-muted">
                  {parseState.message}{parseState.missing.length > 0 ? ` Could not find: ${parseState.missing.join(", ")}.` : ""}
                </p>
              )}
            </section>
          )}
        </div>

        <section aria-labelledby="trip-where-heading" className="space-y-6">
          <GroupHeading id="trip-where-heading" title="Where and when" helper="Choose your destination and an optional start date." />
          <div>
            <label htmlFor="trip-destination" className="text-small font-semibold text-text">
              Destination
            </label>
            <DestinationCombobox
              id="trip-destination"
              names={destinationNames(options)}
              value={values.destination}
              onChange={(name) => update("destination", name)}
              invalid={Boolean(visibleErrors.destination)}
              describedBy={describedBy("trip-destination", { error: visibleErrors.destination })}
              inputClassName={`${inputBase} ${visibleErrors.destination ? "border-danger hover:border-danger" : "border-border-strong"}`}
            />
            <FieldMessage id="trip-destination" error={visibleErrors.destination} />
          </div>
          <div>
            <label htmlFor="trip-start-date" className="text-small font-semibold text-text">
              Start date
            </label>
            <input
              id="trip-start-date"
              type="date"
              min={forecastWindow?.start}
              max={maxStartDate}
              value={values.startDate}
              onChange={(event) => update("startDate", event.target.value)}
              aria-invalid={Boolean(visibleErrors.startDate)}
              aria-describedby={describedBy("trip-start-date", { hint: dateHint, error: visibleErrors.startDate })}
              className={`${inputBase} mt-2 ${visibleErrors.startDate ? "border-danger hover:border-danger" : "border-border-strong"}`}
            />
            <FieldMessage id="trip-start-date" hint={dateHint} error={visibleErrors.startDate} />
            {dateOutsideForecast && !visibleErrors.startDate && (
              <p role="status" className="mt-1 text-small text-text-muted">
                This date is outside the forecast window; the plan can still be created without a forecast.
              </p>
            )}
          </div>
        </section>

        <section aria-labelledby="trip-details-heading" className="space-y-6">
          <GroupHeading id="trip-details-heading" title="Your trip" helper="Set your budget, trip length and pace." />
          <div className="grid gap-6 sm:grid-cols-2">
            <div>
              <label htmlFor="trip-days" className="text-small font-semibold text-text">
                Days
              </label>
              <input
                id="trip-days"
                type="number"
                inputMode="numeric"
                min={options.day_range.min}
                max={options.day_range.max}
                step="1"
                value={values.days}
                onChange={(event) => update("days", event.target.value)}
                aria-invalid={Boolean(visibleErrors.days)}
                aria-describedby={describedBy("trip-days", { hint: daysHint, error: visibleErrors.days })}
                className={`${inputBase} mt-2 ${visibleErrors.days ? "border-danger hover:border-danger" : "border-border-strong"}`}
              />
              <FieldMessage id="trip-days" hint={daysHint} error={visibleErrors.days} />
            </div>

            <div>
              <label htmlFor="trip-budget" className="text-small font-semibold text-text">
                Budget (INR)
              </label>
              <input
                id="trip-budget"
                type="number"
                inputMode="decimal"
                min="0"
                step="any"
                value={values.budget}
                onChange={(event) => update("budget", event.target.value)}
                aria-invalid={Boolean(visibleErrors.budget)}
                aria-describedby={describedBy("trip-budget", { hint: budgetHint, error: visibleErrors.budget })}
                className={`${inputBase} mt-2 ${visibleErrors.budget ? "border-danger hover:border-danger" : "border-border-strong"}`}
              />
              <FieldMessage id="trip-budget" hint={budgetHint} error={visibleErrors.budget} />
            </div>
          </div>

          <fieldset
            className="min-w-0"
            aria-describedby={describedBy("trip-style", { error: visibleErrors.style })}
          >
            <legend className="text-small font-semibold text-text">Pace</legend>
            <div className="mt-2 grid grid-cols-2 gap-1 rounded-control border border-border-strong bg-surface p-1">
              {options.styles.map((style, index) => (
                <label
                  key={style}
                  className="flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-tag px-3 text-small font-semibold text-text transition-colors duration-(--duration-press) ease-standard hover:bg-surface-muted has-checked:bg-primary has-checked:text-on-primary has-checked:hover:bg-primary-hover has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-primary has-disabled:cursor-not-allowed has-disabled:text-text-muted has-disabled:has-checked:bg-surface-muted"
                >
                  <input
                    id={`trip-style-${index}`}
                    type="radio"
                    name="trip-style"
                    value={style}
                    checked={values.style === style}
                    onChange={() => update("style", style)}
                    className="sr-only"
                  />
                  {values.style === style && <Check aria-hidden="true" className="size-4" />}
                  {capitalise(style)}
                </label>
              ))}
            </div>
            <FieldMessage id="trip-style" error={visibleErrors.style} />
          </fieldset>
        </section>

        <section aria-labelledby="trip-preferences-heading" className="space-y-6">
          <GroupHeading id="trip-preferences-heading" title="Preferences" helper="Pick interests and any food or family needs." />
          <fieldset
            className="min-w-0"
            aria-describedby={describedBy("trip-interests", { error: visibleErrors.interests })}
          >
            <legend className="text-small font-semibold text-text">Interests</legend>
            <div className="mt-2 flex flex-wrap gap-2">
              {options.interest_suggestions.map((interest, index) => {
                const selected = values.interests.includes(interest);
                return (
                  <button
                    key={interest}
                    id={`trip-interest-${index}`}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => toggleInterest(interest)}
                    className={`inline-flex min-h-11 items-center gap-1.5 rounded-pill border px-4 text-small transition-colors duration-(--duration-press) ease-standard disabled:cursor-not-allowed disabled:border-border disabled:bg-surface-muted disabled:text-text-muted ${
                      selected
                        ? "border-primary bg-primary-soft font-semibold text-text hover:border-primary-hover"
                        : "border-border-strong bg-surface text-text hover:bg-surface-muted"
                    }`}
                  >
                    {selected && <Check aria-hidden="true" className="size-4 text-primary" />}
                    {capitalise(interest)}
                  </button>
                );
              })}
            </div>
            <label htmlFor="trip-interests-other" className="mt-4 block text-small font-semibold text-text">
              Other interests
            </label>
            <input
              id="trip-interests-other"
              type="text"
              value={values.otherInterests}
              onChange={(event) => update("otherInterests", event.target.value)}
              aria-invalid={Boolean(visibleErrors.interests)}
              aria-describedby={describedBy("trip-interests-other", { hint: otherHint })}
              className={`${inputBase} mt-2 ${visibleErrors.interests ? "border-danger hover:border-danger" : "border-border-strong"}`}
            />
            <FieldMessage id="trip-interests-other" hint={otherHint} />
            <FieldMessage id="trip-interests" error={visibleErrors.interests} />
          </fieldset>

          <fieldset className="min-w-0">
            <legend className="text-small font-semibold text-text">Food preference</legend>
            <div className="mt-2 grid grid-cols-2 gap-1 rounded-control border border-border-strong bg-surface p-1">
              {["any", "vegetarian"].map((diet, index) => (
                <label
                  key={diet}
                  className="flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-tag px-3 text-small font-semibold text-text transition-colors duration-(--duration-press) ease-standard hover:bg-surface-muted has-checked:bg-primary has-checked:text-on-primary has-checked:hover:bg-primary-hover has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-primary has-disabled:cursor-not-allowed has-disabled:text-text-muted has-disabled:has-checked:bg-surface-muted"
                >
                  <input
                    id={`trip-diet-${index}`}
                    type="radio"
                    name="trip-diet"
                    value={diet}
                    checked={values.diet === diet}
                    onChange={() => update("diet", diet)}
                    className="sr-only"
                  />
                  {values.diet === diet && <Check aria-hidden="true" className="size-4" />}
                  {capitalise(diet)}
                </label>
              ))}
            </div>
            <p className="mt-2 text-small text-text-muted">Choose vegetarian for meat-free food suggestions.</p>
          </fieldset>

          <div className="flex items-center justify-between gap-4 rounded-control border border-border-strong bg-surface p-4">
            <div className="min-w-0">
              <p id="trip-children-label" className="text-small font-semibold text-text">Travelling with children</p>
              <p className="mt-1 text-small text-text-muted">Keeps days shorter and avoids nightlife.</p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={values.withChildren}
              aria-labelledby="trip-children-label"
              onClick={() => update("withChildren", !values.withChildren)}
              className={`relative inline-flex h-8 w-14 shrink-0 items-center rounded-pill border transition-colors duration-(--duration-press) ease-standard disabled:cursor-not-allowed ${values.withChildren ? "border-primary bg-primary" : "border-border-strong bg-surface-muted"}`}
            >
              <span aria-hidden="true" className={`inline-block size-6 rounded-pill bg-surface shadow-1 transition-transform duration-(--duration-press) ease-standard motion-reduce:transition-none ${values.withChildren ? "translate-x-7" : "translate-x-1"}`} />
            </button>
          </div>
        </section>

        {advancedAvailable && (
          <div>
            <DisclosureButton open={advancedOpen} controls="trip-advanced-panel" onClick={() => setAdvancedOpen((open) => !open)}>
              Advanced
            </DisclosureButton>
            {advancedOpen && (
              <div id="trip-advanced-panel" className="mt-2 rounded-control border border-border-strong bg-surface-muted p-4">
                <fieldset className="min-w-0">
                  <legend className="text-small font-semibold text-text">Planning mode</legend>
                  <div className="mt-2 grid grid-cols-2 gap-1 rounded-control border border-border-strong bg-surface p-1">
                    {[
                      { value: "workflow", label: "Standard" },
                      { value: "multi_agent", label: "Team review (beta)" },
                    ].map((mode, index) => (
                      <label
                        key={mode.value}
                        className="flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-tag px-3 text-small font-semibold text-text transition-colors duration-(--duration-press) ease-standard hover:bg-surface-muted has-checked:bg-primary has-checked:text-on-primary has-checked:hover:bg-primary-hover has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-primary has-disabled:cursor-not-allowed has-disabled:text-text-muted has-disabled:has-checked:bg-surface-muted"
                      >
                        <input
                          id={`trip-mode-${index}`}
                          type="radio"
                          name="trip-mode"
                          value={mode.value}
                          checked={values.planningMode === mode.value}
                          onChange={() => update("planningMode", mode.value)}
                          className="sr-only"
                        />
                        {values.planningMode === mode.value && <Check aria-hidden="true" className="size-4" />}
                        {mode.label}
                      </label>
                    ))}
                  </div>
                  <p className="mt-2 text-small text-text-muted">
                    A budget reviewer and a route reviewer check your plan and an editor combines their suggestions. Takes longer.
                  </p>
                </fieldset>
              </div>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-border-strong bg-surface p-4">
          <label className="flex min-w-0 items-center gap-3 text-small font-semibold text-text">
            <input
              type="checkbox"
              checked={rememberPrefs}
              onChange={(event) => setRemember(event.target.checked)}
              className="size-5 accent-primary"
            />
            Remember my preferences on this device
          </label>
          {rememberPrefs && (
            <button
              type="button"
              onClick={clearRemembered}
              className="inline-flex min-h-11 items-center rounded-control px-3 text-small font-semibold text-primary underline underline-offset-2 hover:bg-primary-soft"
            >
              Clear
            </button>
          )}
        </div>

        <div className="space-y-3">
          {hasFormChanges && onUpdatePlan && (
            <button
              type="button"
              disabled={planning}
              onClick={() => {
                const outcome = validateTrip(values, options);
                if (outcome.request) {
                  setShowErrors(false);
                  onUpdatePlan(outcome.request);
                } else {
                  setShowErrors(true);
                  setAttempt((count) => count + 1);
                }
              }}
              className="inline-flex min-h-11 w-full items-center justify-center rounded-control border border-primary bg-surface px-5 text-body font-semibold text-primary transition-colors duration-(--duration-press) ease-standard hover:bg-primary-soft disabled:cursor-not-allowed disabled:opacity-60"
            >
              Update plan
            </button>
          )}
          <button
            type="submit"
            disabled={planning}
            className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-control bg-primary px-5 text-body font-semibold text-on-primary shadow-1 transition-[background-color,translate] duration-(--duration-press) ease-standard hover:bg-primary-hover active:translate-y-px active:bg-primary-hover disabled:cursor-wait disabled:hover:bg-primary disabled:active:translate-y-0 motion-reduce:active:translate-y-0"
          >
            {planning ? (
              <>
                <Spinner />
                Planning...
              </>
            ) : (
              "Plan my trip"
            )}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
