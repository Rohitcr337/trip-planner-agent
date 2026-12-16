import { useCallback, useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";
import { fetchOptions, streamPlan } from "./api.js";
import AuthProvider, { useAuth } from "./components/AuthProvider.jsx";
import Header from "./components/Header.jsx";
import Footer from "./components/Footer.jsx";
import NotFound from "./components/NotFound.jsx";
import TripForm from "./components/TripForm.jsx";
import LayoutMenu from "./components/LayoutMenu.jsx";
import ErrorAlert from "./components/ErrorAlert.jsx";
import ProgressSteps from "./components/ProgressSteps.jsx";
import ItineraryTimeline from "./components/ItineraryTimeline.jsx";
import MapView from "./components/MapView.jsx";
import PlanSummary from "./components/PlanSummary.jsx";
import ColumnLayout from "./components/ColumnLayout.jsx";
import SavedTrips from "./components/SavedTrips.jsx";
import EntryScreen from "./components/EntryScreen.jsx";
import AskGuidePanel from "./components/AskGuidePanel.jsx";
import { applyResize, clampFractions, COLUMN_KEYS, DEFAULT_FRACTIONS, DIVIDER_WIDTH, MIN_COLUMN_WIDTHS, readLayout, resetPair, writeLayout } from "./layout.js";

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
  const [selectedDay, setSelectedDay] = useState(null);
  const [readyChipVisible, setReadyChipVisible] = useState(false);
  const [fractions, setFractions] = useState(() => readLayout() || DEFAULT_FRACTIONS);
  const [availableWidth, setAvailableWidth] = useState(0);
  const [destinations, setDestinations] = useState([]);
  const controllerRef = useRef(null);
  const columnsRef = useRef(null);

  useEffect(() => () => controllerRef.current?.abort(), []);
  useEffect(() => { setSelectedDay(null); }, [plan.result]);
  useEffect(() => {
    if (!readyChipVisible) return undefined;
    const timer = window.setTimeout(() => setReadyChipVisible(false), 3000);
    return () => window.clearTimeout(timer);
  }, [readyChipVisible]);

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
    setReadyChipVisible(false);
    setPlan((current) => ({ ...current, status: "planning", request: planningRequest, steps: [], message: "", error: null }));
    await streamPlan(planningRequest, ({ type, data }) => {
      if (controller.signal.aborted) return;
      if (type === "step") {
        setPlan((current) => ({ ...current, steps: [...current.steps, data] }));
      } else if (type === "result") {
        setReadyChipVisible(true);
        setPlan((current) => ({ ...current, status: "complete", result: data, error: null }));
      } else if (type === "error") {
        const message = resolveErrorMessage(data);
        setPlan((current) => ({ ...current, status: "error", message, error: data }));
      }
    }, { signal: controller.signal });
  };

  const handleFormRequestChange = useCallback((request) => setFormRequest(request), []);
  const handleOptionsChange = useCallback((options) => {
    setAskGuideEnabled(options?.ask_guide_enabled !== false);
    setDestinations(Array.isArray(options?.destinations) ? options.destinations : []);
  }, []);
  const hasPlan = Boolean(plan.result);
  const hasFormChanges = Boolean(plan.result && (!formRequest || requestKey(formRequest) !== requestKey(plan.request)));

  useEffect(() => {
    const node = columnsRef.current;
    if (!node || typeof ResizeObserver === "undefined") {
      setAvailableWidth(node?.clientWidth || 0);
      return undefined;
    }
    const observer = new ResizeObserver((entries) => {
      setAvailableWidth(entries[0]?.contentRect.width || node.clientWidth || 0);
    });
    observer.observe(node);
    setAvailableWidth(node.clientWidth || 0);
    return () => observer.disconnect();
  }, [hasPlan]);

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
  const updatePlan = (overrideRequest = formRequest) => {
    if (!overrideRequest) return;
    startPlan(overrideRequest, avoid);
  };

  const layoutWidth = Math.max(0, (availableWidth || 1200) - (hasPlan ? (COLUMN_KEYS.length - 1) * DIVIDER_WIDTH : 0));
  const minimumWidths = COLUMN_KEYS.map((key) => MIN_COLUMN_WIDTHS[key]);
  const columnFractions = hasPlan ? clampFractions(fractions, layoutWidth, minimumWidths) : DEFAULT_FRACTIONS;
  const handleColumnResize = (index, deltaPx, base) => {
    const next = applyResize(base || columnFractions, index, deltaPx, layoutWidth, minimumWidths);
    setFractions(next);
    writeLayout(next);
  };
  const handleResetDivider = (index) => {
    const next = resetPair(fractions, index);
    setFractions(next);
    writeLayout(next);
  };
  const selectLayout = (preset) => {
    const next = preset.slice();
    setFractions(next);
    writeLayout(next);
  };
  const resetLayout = () => selectLayout(DEFAULT_FRACTIONS);
  const destinationName = (plan.request?.destination || plan.result?.draft?.city || "").toLowerCase();
  const destinationCenter = destinations.find((item) => item?.name?.toLowerCase() === destinationName) || null;
  const mapCenter = plan.result?.city_center
    || (destinationCenter ? { lat: destinationCenter.lat, lon: destinationCenter.lon } : null);

  const tripForm = (
    <TripForm
      initialRequest={formRequest || plan.request}
      hasFormChanges={hasFormChanges}
      onUpdatePlan={(request) => updatePlan(request)}
      onSubmit={(request) => startPlan(request, avoid)}
      onRequestChange={handleFormRequestChange}
      onAvoidChange={setAvoid}
      onOptionsChange={handleOptionsChange}
      planning={plan.status === "planning"}
    />
  );
  const planColumn = (
    <div className="min-w-0 space-y-8">
      {plan.result && <PlanSummary request={plan.request || {}} result={plan.result} formChanged={hasFormChanges} />}
      {plan.result && <ItineraryTimeline draft={plan.result.draft} costsAreEstimates={plan.result.costs_are_estimates === true} status={plan.status} onSwap={plan.result ? swapStop : undefined} selectedDay={selectedDay} onSelectDay={setSelectedDay} />}
      {askGuideEnabled && plan.result && <AskGuidePanel destination={plan.request?.destination || plan.result?.draft?.city} />}
    </div>
  );
  const formColumn = (
    <section
      aria-labelledby="form-heading"
      className="no-print rounded-card bg-surface p-4 shadow-1 sm:p-6"
    >
      <h2 id="form-heading" className="text-h3 text-text">
        Plan your trip
      </h2>
      {tripForm}
    </section>
  );
  const mapColumn = plan.result ? (
    <MapView key={plan.result.draft?.city} draft={plan.result.draft} cityCenter={mapCenter} selectedDay={selectedDay} />
  ) : null;
  const layoutMenu = hasPlan ? <LayoutMenu fractions={columnFractions} onSelect={selectLayout} onReset={resetLayout} /> : null;

  const resultsContent = (
    <section aria-label={hasPlan ? "Trip results" : "Itinerary results"} className="min-w-0">
      <p aria-live="polite" aria-atomic="true" className="sr-only">
        {plan.status === "complete" ? "Planning finished. Your itinerary is below." : ""}
      </p>
      <div className="space-y-6 lg:space-y-8">
        {readyChipVisible && plan.status === "complete" && (
          <div className="no-print flex items-center">
            <span className="inline-flex items-center gap-1.5 rounded-pill bg-success-soft px-3 py-1 text-caption font-semibold text-success">
              <Check aria-hidden="true" className="size-4" />
              Plan ready
            </span>
          </div>
        )}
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
        {(plan.status === "planning" || plan.status === "error") && (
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
          {hasPlan ? (
            <div ref={columnsRef} className="mt-8">
              <div className="mb-4 flex justify-end">{layoutMenu}</div>
              <ColumnLayout
                columns={[
                  { key: "form", className: "min-[1120px]:sticky min-[1120px]:top-6 min-[1120px]:self-start", content: formColumn },
                  { key: "plan", content: planColumn },
                  { key: "map", className: "min-[1120px]:sticky min-[1120px]:top-6 min-[1120px]:self-start", content: mapColumn },
                ]}
                fractions={columnFractions}
                minimumWidths={minimumWidths}
                availableWidth={layoutWidth}
                onResize={handleColumnResize}
                onResetDivider={handleResetDivider}
              />
            </div>
          ) : plan.status === "planning" ? (
            <ItineraryTimeline draft={null} status={plan.status} unresolved={[]} />
          ) : null}
        </div>
      </div>
    </section>
  );

  return (
    <>
      {hasPlan ? (
        <section className="py-4">
          <h1 className="truncate text-h3 text-text">
            Trip plans with guide notes and clear costs.
          </h1>
        </section>
      ) : (
        <section className="max-w-prose py-8 lg:py-12">
          <h1 className="text-display-phone text-text sm:text-display">
            Trip plans with guide notes and clear costs.
          </h1>
          <p className="mt-3 text-large text-text-muted">
            Itineraries built from travel guides, balanced against your budget and travel times.
          </p>
        </section>
      )}

      {hasPlan ? resultsContent : (
        <div className="grid gap-8 lg:grid-cols-[var(--container-form)_minmax(0,1fr)] lg:gap-12">
          <section
            aria-labelledby="form-heading"
            className="no-print rounded-card bg-surface p-4 shadow-1 sm:p-6 lg:sticky lg:top-6 lg:self-start"
          >
            <h2 id="form-heading" className="text-h3 text-text">
              Plan your trip
            </h2>
            {tripForm}
          </section>

          {resultsContent}
        </div>
      )}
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
  const showEntry = homeRoute && authReady && !user && !entrySeen;
  return (
    <div className="flex min-h-screen flex-col bg-bg text-text">
      <Header onSwitchAccount={switchAccount} showSignIn={!showEntry} />
      {((homeRoute && !showEntry) || tripMatch) && <PreviewNotice />}
      <main className="mx-auto w-full max-w-content flex-1 px-4 pb-16 sm:px-6 xl:max-w-wide">
        {showEntry ? (
          <EntryScreen
            onContinueGuest={continueAsGuest}
            onSignIn={() => openSignIn()}
            onCreateAccount={() => openSignIn(null, "", "create")}
          />
        ) : tripMatch ? <SavedTrips tripId={tripMatch[1] || null} navigate={navigate} /> : homeRoute ? <Planner /> : <NotFound />}
      </main>
      <Footer />
    </div>
  );
}

export default function App() {
  return <AuthProvider><AppShell /></AuthProvider>;
}
