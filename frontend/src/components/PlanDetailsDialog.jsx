import { useEffect, useRef } from "react";
import { CheckCircle2, CircleDashed, CircleX, ClipboardList, Route, Wrench, X } from "lucide-react";
import { plainLanguage } from "../format.js";

const CHECK_LABELS = {
  budget: "Budget fits",
  logistics: "Travel times checked where possible",
  sources: "Places come from our guides",
  avoid: "Places you asked to avoid",
  preferences: "Your preferences respected",
  grounding: "Places come from our guides",
  candidate_selection: "Guide choices",
};
const STEP_LABELS = {
  intake: "Trip details", retrieve: "Guide research", fetch: "Weather and costs",
  draft: "Draft plan", draft_itinerary: "Draft plan", locate: "Map lookup",
  check: "Checks", "hard checks": "Checks", revise: "Revision", mark_unresolved: "Unresolved items",
  critic: "Review", editor: "Final edit",
};
const STEP_ICONS = { tool: Wrench, model: Route, code: CheckCircle2 };

function checkState(check) {
  if (/^\s*skipped:/i.test(check.reason || "")) return { label: "Not checked", Icon: CircleDashed, tone: "text-text-muted" };
  return check.passed
    ? { label: "Looks good", Icon: CheckCircle2, tone: "text-success" }
    : { label: "Needs attention", Icon: CircleX, tone: "text-danger" };
}

function traceLine(step) {
  const name = STEP_LABELS[step.name] || plainLanguage(step.name);
  const outcome = plainLanguage(step.outcome || "");
  return `${name}: ${outcome}`;
}

function reviewLines(critic) {
  if (!critic || critic.setting === "off" || critic.skipped) return [];
  const lines = [];
  if (critic.verdict) lines.push(`Review: ${plainLanguage(critic.verdict)}`);
  if (Array.isArray(critic.issues) && critic.issues.length) lines.push(`Review notes: ${critic.issues.length}`);
  if (Array.isArray(critic.swaps) && critic.swaps.length) lines.push(`Swaps suggested: ${critic.swaps.length}`);
  if (Array.isArray(critic.applied) && critic.applied.length) lines.push(`Applied: ${critic.applied.length}`);
  if (Array.isArray(critic.rejected) && critic.rejected.length) lines.push(`Skipped: ${critic.rejected.length}`);
  return lines;
}

function multiAgentLines(multiAgent) {
  if (!multiAgent || multiAgent.mode !== "multi_agent") return [];
  if (multiAgent.agent_status === "fallback") {
    return ["Team review could not finish, so we used standard planning."];
  }
  const agents = multiAgent.agents || {};
  const editor = multiAgent.editor || {};
  const lines = [
    `Budget review: ${Number(agents.budget?.proposals || 0)} suggestions`,
    `Route review: ${Number(agents.logistics?.proposals || 0)} suggestions`,
    `Editor: applied ${Number(editor.applied || 0)}, skipped ${Number(editor.skipped || 0)}`,
  ];
  for (const item of multiAgent.skipped || []) {
    if (item?.reason) lines.push(`Skipped ${item.id || "a suggestion"}: ${plainLanguage(item.reason)}`);
  }
  return lines;
}

export default function PlanDetailsDialog({ open, onClose, checks = [], trace = [], critic = null, provider = "", multiAgent = null }) {
  const panelRef = useRef(null);
  const closeRef = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    closeRef.current?.focus();
    function onKey(event) {
      if (event.key === "Escape") { onClose?.(); return; }
      if (event.key !== "Tab") return;
      const items = [...(panelRef.current?.querySelectorAll("button, a[href]") || [])].filter((item) => !item.disabled);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose?.(); }}>
      <section ref={panelRef} role="dialog" aria-modal="true" aria-labelledby="plan-details-heading" className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-card bg-surface p-6 shadow-3">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 id="plan-details-heading" className="text-h3">Plan details</h2>
            {provider && <p className="mt-1 text-small text-text-muted">Made with {plainLanguage(provider)}.</p>}
          </div>
          <button ref={closeRef} type="button" onClick={onClose} aria-label="Close plan details" className="inline-flex size-11 shrink-0 items-center justify-center rounded-control border border-border-strong text-text hover:bg-surface-muted"><X aria-hidden="true" className="size-5" /></button>
        </div>

        <section aria-labelledby="checked-heading" className="mt-8">
          <h3 id="checked-heading" className="flex items-center gap-2 text-h3"><ClipboardList aria-hidden="true" className="size-5 text-primary" />What we checked</h3>
          {checks.length ? (
            <ul className="mt-4 space-y-3">
              {checks.map((check, index) => {
                const state = checkState(check);
                return (
                  <li key={index} className="flex items-start gap-3 rounded-control bg-surface-muted p-3">
                    <state.Icon aria-hidden="true" className={`mt-0.5 size-5 shrink-0 ${state.tone}`} />
                    <div className="min-w-0">
                      <p className="text-small font-semibold">{CHECK_LABELS[check.name] || plainLanguage(check.name)}</p>
                      <p className="mt-1 break-words text-small text-text-muted">{state.label} · {plainLanguage(check.reason)}</p>
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : <p className="mt-4 text-small text-text-muted">No checks were reported.</p>}
        </section>

        <section aria-labelledby="made-heading" className="mt-8">
          <h3 id="made-heading" className="flex items-center gap-2 text-h3"><Route aria-hidden="true" className="size-5 text-primary" />How it was put together</h3>
          {reviewLines(critic).length > 0 && (
            <ul className="mt-4 space-y-2 text-small text-text-muted">{reviewLines(critic).map((line) => <li key={line}>{line}</li>)}</ul>
          )}
          {multiAgentLines(multiAgent).length > 0 && (
            <ul className="mt-4 space-y-2 text-small text-text-muted">{multiAgentLines(multiAgent).map((line) => <li key={line}>{line}</li>)}</ul>
          )}
          {trace.length ? (
            <ol className="mt-4 space-y-3">
              {trace.map((step, index) => {
                const Icon = STEP_ICONS[step.kind] || CheckCircle2;
                return (
                  <li key={index} className="flex items-start gap-3">
                    <span className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-pill bg-primary-soft text-primary"><Icon aria-hidden="true" className="size-4" /></span>
                    <p className="min-w-0 flex-1 break-words text-small text-text-muted">{traceLine(step)}</p>
                  </li>
                );
              })}
            </ol>
          ) : <p className="mt-4 text-small text-text-muted">No steps were reported.</p>}
        </section>
      </section>
    </div>
  );
}
