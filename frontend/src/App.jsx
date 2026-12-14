import { useCallback, useEffect, useRef, useState } from "react";
import { fetchOptions, streamPlan } from "./api.js";
import AuthProvider, { useAuth } from "./components/AuthProvider.jsx";
import Header from "./components/Header.jsx";
import Footer from "./components/Footer.jsx";
import NotFound from "./components/NotFound.jsx";
import TripForm from "./components/TripForm.jsx";
import PreviewChip from "./components/PreviewChip.jsx";
import ErrorAlert from "./components/ErrorAlert.jsx";
import ProgressSteps from "./components/ProgressSteps.jsx";
import ItineraryTimeline from "./components/ItineraryTimeline.jsx";
import MapView from "./components/MapView.jsx";
import PlanSummary from "./components/PlanSummary.jsx";
import PlanDetailsDialog from "./components/PlanDetailsDialog.jsx";
import AboutPage from "./components/AboutPage.jsx";
import SavedTrips from "./components/SavedTrips.jsx";
import EntryScreen from "./components/EntryScreen.jsx";
import AskGuidePanel from "./components/AskGuidePanel.jsx";

export const ENTRY_STORAGE_KEY = "cairn_entry_seen";
export const PREVIEW_NOTICE_STORAGE_KEY = "cairn_preview_notice_dismissed";

const HOME_PATHS = new Set(["/", "/index.html"]);

function entryWasSeen() {
  try {
    return window.sessionStorage.getItem(ENTRY_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function setEntrySeen(seen) {
  try {
    if (seen) window.sessionStorage.setItem(ENTRY_STORAGE_KEY, "1");
    else window.sessionStorage.removeItem(ENTRY_STORAGE_KEY);
  } catch {
    // The in-memory state still applies if browser storage is unavailable.
  }
}

function previewNoticeDismissed() {
  try {
    return window.sessionStorage.getItem(PREVIEW_NOTICE_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function dismissPreviewNotice() {
  try {
    window.sessionStorage.setItem(PREVIEW_NOTICE_STORAGE_KEY, "1");
  } catch {
    // The in-memory state still applies if browser storage is unavailable.
  }
}

function weatherUnavailableReason(status) {
  const reason = String(status?.reason || "").trim();
  if (!reason) return "Forecast unavailable.";
  if (/no start date/i.test(reason)) return "Add a start date to include the forecast.";
  if (/outside (?:the )?forecast window|forecast is unavailable for/i.test(reason)) return "A forecast is not available for those dates.";
  return `Forecast unavailable: ${reason}`;
}

export const ERROR_MESSAGES = {
  destination_unavailable: "That destination isn't available yet.",
  model_unavailable: "The planning model is temporarily unavailable. Please retry.",
  quota_reached: "Daily planning limit reached. Please try again tomorrow.",
  index_missing: "The travel guide index is not available. Please try again later.",
  plan_failed: "Planning failed. Please retry.",
};

export function resolveErrorMessage(data) {
  if (!data) return "Planning failed. Please retry.";
  if (data.code === "destination_unavailable" && data.message) return data.message;
  if (data.code && ERROR_MESSAGES[data.code]) return data.message || ERROR_MESSAGES[data.code];
  return data.message || "Planning failed. Please retry.";
}

function Planner() {
  const [plan, setPlan] = useState({ status: "idle", request: null, steps: [], result: null, message: "", error: null });
  const [formRequest, setFormRequest] = useState(null);
  const [avoid, setAvoid] = useState([]);
  const [swapCount, setSwapCount] = useState(0);
  const [askGuideEnabled, setAskGuideEnabled] = useState(true);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const controllerRef = useRef(null);

  useEffect(() => () => controllerRef.current?.abort(), []);

  const requestKey = (request) => JSON.stringify({
    destination: request?.destination,
    days: request?.days,
    budget: request?.budget,
    interests: request?.interests,
    style: request?.style,
    start_date: request?.start_date,
    with_children: request?.with_children === true,
    diet: request?.diet === "vegetarian" ? "vegetarian" : "any",
    mode: request?.mode === "multi_agent" ? "multi_agent" : "workflow",
  });

  const startPlan = async (request, nextAvoid = avoid) => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const planningRequest = { ...request, avoid: nextAvoid };
    setPlan((current) => ({ ...current, status: "planning", request: planningRequest, steps: [], message: "", error: null }));
    await streamPlan(planningRequest, ({ type, data }) => {
      if (controller.signal.aborted) return;
      if (type === "step") {
        setPlan((current) => ({ ...current, steps: [...current.steps, data] }));
      } else if (type === "result") {
        setPlan((current) => ({ ...current, status: "complete", result: data, error: null }));
      } else if (type === "error") {
        const message = resolveErrorMessage(data);
        setPlan((current) => ({ ...current, status: "error", message, error: data }));
      }
    }, { signal: controller.signal });
  };

  const handleFormRequestChange = useCallback((request) => setFormRequest(request), []);
  const handleOptionsChange = useCallback((options) => setAskGuideEnabled(options?.ask_guide_enabled !== false), []);
  const hasFormChanges = Boolean(plan.result && (!formRequest || requestKey(formRequest) !== requestKey(plan.request)));

  const replanWithAvoid = (nextAvoid) => {
    if (!plan.request || swapCount >= 10 && nextAvoid.length > avoid.length) return;
    setAvoid(nextAvoid);
    setSwapCount((count) => nextAvoid.length > avoid.length ? count + 1 : count);
    startPlan({ ...plan.request, avoid: undefined }, nextAvoid);
  };

  const swapStop = (name) => {
    if (avoid.some((item) => item.toLowerCase() === name.toLowerCase()) || swapCount >= 10) return;
    replanWithAvoid([...avoid, name]);
  };

  const removeAvoid = (name) => replanWithAvoid(avoid.filter((item) => item !== name));
  const clearAvoid = () => replanWithAvoid([]);
  const updatePlan = () => {
    if (!formRequest) return;
    startPlan(formRequest, avoid);
  };

  return (
    <>
      <section className="max-w-prose py-8 lg:py-12">
        <h1 className="text-display-phone text-text sm:text-display">
          Trip plans, traced to their sources.
        </h1>
        <p className="mt-3 text-large text-text-muted">
          Itineraries built from travel guides, checked against your budget and travel times.
        </p>
      </section>

      <div className="grid gap-8 lg:grid-cols-[var(--container-form)_minmax(0,1fr)] lg:gap-12">
        <section
          aria-labelledby="form-heading"
          className="no-print rounded-card bg-surface p-4 shadow-1 sm:p-6 lg:sticky lg:top-6 lg:self-start"
        >
          <h2 id="form-heading" className="text-h3 text-text">
            Plan your trip
          </h2>
          <TripForm onSubmit={(request) => startPlan(request, avoid)} onRequestChange={handleFormRequestChange} onAvoidChange={setAvoid} onOptionsChange={handleOptionsChange} planning={plan.status === "planning"} />
        </section>

        <section aria-labelledby="results-heading" className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <h2 id="results-heading" className="text-h2-phone text-text sm:text-h2">
              {plan.request?.destination || "Your itinerary"}
            </h2>
            {plan.result?.demo === true && <PreviewChip />}
          </div>
          {plan.result?.notice && (
            <p role="status" className="mt-2 text-small text-text-muted">{plan.result.notice}</p>
          )}
          {plan.result?.weather_status?.available === false && (
            <p role="status" className="mt-2 text-small text-text-muted">{weatherUnavailableReason(plan.result.weather_status)}</p>
          )}
          <div className="mt-6 space-y-8 lg:space-y-12">
            {avoid.length > 0 && (
              <section aria-label="Places to avoid" className="no-print space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-small font-semibold text-text">Avoiding:</span>
                  {avoid.map((name) => (
                    <button
                      type="button"
                      key={name}
                      onClick={() => removeAvoid(name)}
                      className="inline-flex min-h-11 items-center gap-2 rounded-pill bg-primary-soft px-3 text-small text-text hover:bg-surface-muted"
                      aria-label={`Stop avoiding ${name}`}
                    >
                      {name} <span aria-hidden="true">x</span>
                    </button>
                  ))}
                  <button type="button" onClick={clearAvoid} className="min-h-11 rounded-control px-3 text-small font-semibold text-primary underline underline-offset-2">
                    Clear all
                  </button>
                </div>
                <p className="text-small text-text-muted">Re-planning builds a new plan that avoids these places.</p>
              </section>
            )}
            {hasFormChanges && (
              <button type="button" onClick={updatePlan} className="min-h-11 rounded-control bg-primary px-4 text-small font-semibold text-on-primary hover:bg-primary-hover">
                Update plan
              </button>
            )}
            {plan.status !== "idle" && (
              <ProgressSteps steps={plan.steps} status={plan.status} message={plan.message} />
            )}
            {plan.status === "error" && (
              <ErrorAlert
                title="Your plan could not be completed"
                message={plan.message}
                onRetry={plan.error?.retryable !== false ? () => startPlan(plan.request, avoid) : undefined}
              />
            )}
            <div aria-busy={plan.status === "planning"} className={plan.status === "planning" && plan.result ? "opacity-60 transition-opacity" : ""}>
              {plan.result ? (
                <PlanSummary request={plan.request || {}} result={plan.result} formChanged={hasFormChanges} onPlanDetails={() => setDetailsOpen(true)} />
              ) : plan.status === "planning" ? (
                <ItineraryTimeline draft={null} status={plan.status} unresolved={[]} />
              ) : null}
              {plan.result && (
                <div className="mt-8 grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(18rem,24rem)]">
                  <div className="min-w-0 space-y-8">
                    <ItineraryTimeline draft={plan.result.draft} costsAreEstimates={plan.result.costs_are_estimates === true} unresolved={plan.result.unresolved ?? []} status={plan.status} onSwap={plan.result ? swapStop : undefined} />
                    {askGuideEnabled && <AskGuidePanel destination={plan.request?.destination || plan.result?.draft?.city} />}
                  </div>
                  <div className="lg:sticky lg:top-6 lg:self-start">
                    <MapView key={plan.result.draft?.city} draft={plan.result.draft} cityCenter={plan.result.city_center} />
                  </div>
                </div>
              )}
            </div>
          </div>
          {plan.result && (
            <PlanDetailsDialog
              open={detailsOpen}
              onClose={() => setDetailsOpen(false)}
              checks={plan.result.checks || []}
              trace={plan.result.trace || []}
              critic={plan.result.critic || null}
              provider={plan.result.provider || ""}
              multiAgent={plan.result.multi_agent || null}
            />
          )}
        </section>
      </div>
    </>
  );
}

function PreviewNotice() {
  const [demoMode, setDemoMode] = useState(false);
  const [dismissed, setDismissed] = useState(previewNoticeDismissed);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    fetchOptions({ signal: controller.signal }).then((outcome) => {
      if (active && outcome?.ok) setDemoMode(outcome.options?.demo_mode === true);
    }).catch(() => {});
    return () => {
      active = false;
      controller.abort();
    };
  }, []);
  if (!demoMode || dismissed) return null;
  return (
    <div className="flex items-center justify-center gap-3 border-b border-border bg-surface-muted px-4 py-2 text-small text-text-muted">
      <p>Sample plans from the public preview.</p>
      <button
        type="button"
        aria-label="Close preview notice"
        onClick={() => {
          dismissPreviewNotice();
          setDismissed(true);
        }}
        className="inline-flex min-h-8 items-center rounded-control px-2 text-caption font-semibold text-text hover:bg-surface"
      >
        Close
      </button>
    </div>
  );
}

function AppShell() {
  const { user, authReady, openSignIn, signOut } = useAuth();
  const [route, setRoute] = useState(() => window.location.hash || window.location.pathname);
  const [entrySeen, setEntrySeenState] = useState(entryWasSeen);
  useEffect(() => {
    const syncRoute = () => setRoute(window.location.hash || window.location.pathname);
    window.addEventListener("hashchange", syncRoute);
    return () => window.removeEventListener("hashchange", syncRoute);
  }, []);
  const navigate = (path) => {
    window.location.hash = path.startsWith("#") ? path.slice(1) : path;
    setRoute(window.location.hash);
  };
  const continueAsGuest = () => {
    setEntrySeen(true);
    setEntrySeenState(true);
  };
  const switchAccount = () => {
    void signOut();
    setEntrySeen(false);
    setEntrySeenState(false);
    window.history.replaceState({}, "", window.location.pathname || "/");
    setRoute(window.location.pathname || "/");
  };
  const tripMatch = route.match(/^#?\/trips(?:\/([^/]+))?\/?$/);
  const homeRoute = HOME_PATHS.has(route);
  const aboutRoute = route === "#/about" || route === "/about";
  const showEntry = homeRoute && authReady && !user && !entrySeen;
  return (
    <div className="flex min-h-screen flex-col bg-bg text-text">
      <Header onSwitchAccount={switchAccount} showSignIn={!showEntry} />
      {((homeRoute && !showEntry) || tripMatch) && <PreviewNotice />}
      <main className="mx-auto w-full max-w-content flex-1 px-4 pb-16 sm:px-6">
        {showEntry ? (
          <EntryScreen
            onContinueGuest={continueAsGuest}
            onSignIn={() => openSignIn()}
            onCreateAccount={() => openSignIn(null, "", "create")}
          />
        ) : aboutRoute ? <AboutPage /> : tripMatch ? <SavedTrips tripId={tripMatch[1] || null} navigate={navigate} /> : homeRoute ? <Planner /> : <NotFound />}
      </main>
      <Footer />
    </div>
  );
}

export default function App() {
  return <AuthProvider><AppShell /></AuthProvider>;
}
