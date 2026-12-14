import { Check, CircleAlert } from "lucide-react";
import Spinner from "./Spinner.jsx";

const PHASES = [
  { id: "places", label: "Finding places" },
  { id: "weather", label: "Checking weather and costs" },
  { id: "days", label: "Building your days" },
  { id: "final", label: "Final touches" },
];

const STEP_PHASES = {
  intake: "places",
  retrieve: "places",
  fetch: "weather",
  draft: "days",
  locate: "days",
  revise: "days",
  check: "final",
  multi_agent: "final",
};

const AGENT_PHASE = "final";

function phaseForStep(name) {
  if (STEP_PHASES[name]) return STEP_PHASES[name];
  if (/agent|review|editor|budget|logistics|route|multi_agent/i.test(String(name || ""))) return AGENT_PHASE;
  return "final";
}

function phaseIndex(id) {
  return PHASES.findIndex((phase) => phase.id === id);
}

export default function ProgressSteps({ steps = [], status = "idle", message = "" }) {
  const events = steps
    .map((step, index) => ({ ...step, index, phase: phaseForStep(step.name) }))
    .filter((step) => step.phase);
  const lastEvent = events.at(-1);
  const currentIndex = status === "complete"
    ? PHASES.length
    : status === "planning"
      ? (lastEvent ? phaseIndex(lastEvent.phase) : 0)
      : lastEvent
        ? phaseIndex(lastEvent.phase)
        : 0;
  const progress = status === "complete" ? 100 : Math.round((Math.min(currentIndex, PHASES.length - 1) / PHASES.length) * 100);
  const currentPhase = PHASES[Math.min(currentIndex, PHASES.length - 1)];
  const announcement = status === "error"
    ? message
    : status === "complete"
      ? "Planning finished. Your itinerary is below."
      : `${currentPhase.label} in progress.`;

  return (
    <section aria-labelledby="progress-heading" className="no-print rounded-card bg-surface p-4 shadow-1 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="progress-heading" className="text-h3">Planning progress</h3>
        {status === "complete" && (
          <span className="inline-flex items-center gap-1.5 rounded-pill bg-success-soft px-3 py-1 text-small font-semibold text-success">
            <Check aria-hidden="true" className="size-4" />
            Finished
          </span>
        )}
      </div>
      <p aria-live="polite" aria-atomic="true" className="sr-only">{announcement}</p>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress}
        aria-valuetext={status === "complete" ? "Finished" : `${currentPhase.label} in progress`}
        aria-label="Planning progress"
        className="mt-4 h-2 overflow-hidden rounded-pill bg-surface-muted"
      >
        <div className="h-full rounded-pill bg-primary transition-[width] duration-(--duration-panel) ease-standard motion-reduce:transition-none" style={{ width: `${progress}%` }} />
      </div>
      <ol className="mt-4 grid gap-3 sm:grid-cols-2">
        {PHASES.map((phase, index) => {
          const state = status === "complete" || index < currentIndex ? "complete" : index === currentIndex && status !== "error" ? "current" : "upcoming";
          return (
            <li key={phase.id} className="flex items-center gap-3 rounded-control bg-surface-muted px-3 py-2">
              {state === "complete" ? (
                <Check aria-hidden="true" className="size-5 shrink-0 text-success" />
              ) : state === "current" ? (
                <Spinner className="size-5" showText={false} />
              ) : (
                <span aria-hidden="true" className="size-5 shrink-0 rounded-pill border-2 border-border-strong" />
              )}
              <div className="min-w-0">
                <p className={`text-small ${state === "upcoming" ? "text-text-muted" : "font-semibold text-text"}`}>{phase.label}</p>
                <p className="text-caption text-text-muted">
                  {state === "complete" ? "Done" : state === "current" ? "In progress" : "Up next"}
                </p>
              </div>
            </li>
          );
        })}
      </ol>
      {status === "idle" && <p className="mt-4 text-small text-text-muted">Your plan will appear here as each stage finishes.</p>}
      {status === "error" && (
        <div className="mt-4 flex items-start gap-3 rounded-control bg-danger-soft p-3 text-small text-danger">
          <CircleAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <p><strong className="font-semibold">We could not finish</strong><span className="mt-1 block break-words">{message}</span></p>
        </div>
      )}
    </section>
  );
}
