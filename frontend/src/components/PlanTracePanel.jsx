import { ChevronDown, Code, Sparkles, Wrench } from "lucide-react";

const KINDS = {
  tool: { Icon: Wrench, label: "Tool", tone: "bg-surface-muted text-text-muted" },
  model: { Icon: Sparkles, label: "Model", tone: "bg-primary-soft text-primary" },
  code: { Icon: Code, label: "Code", tone: "bg-success-soft text-success" },
};

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

export default function PlanTracePanel({ trace = [] }) {
  const steps = Array.isArray(trace) ? trace : [];
  const totalCalls = steps.reduce((count, step) => count + (Number.isFinite(step?.calls) ? step.calls : 0), 0);
  return (
    <details className="group rounded-card bg-surface p-4 shadow-1 sm:p-6">
      <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 rounded-control [&::-webkit-details-marker]:hidden">
        <h3 className="flex-1 text-h3">How this plan was made</h3>
        <span className="text-small text-text-muted">{plural(totalCalls, "model call")}</span>
        <ChevronDown aria-hidden="true" className="size-5 shrink-0 text-text-muted transition-transform duration-(--duration-press) group-open:rotate-180" />
      </summary>
      {steps.length ? (
        <ol className="mt-4 space-y-4 border-t border-border pt-4">
          {steps.map((step, index) => {
            const { Icon, label, tone } = KINDS[step.kind] || KINDS.code;
            const seconds = Number.isFinite(step.seconds) ? step.seconds : 0;
            const calls = Number.isFinite(step.calls) ? step.calls : 0;
            return (
              <li key={index} className="flex items-start gap-3">
                <span className={`mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-pill ${tone}`}>
                  <Icon aria-hidden="true" className="size-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <p className="text-small font-semibold">{step.name}</p>
                    <span className="text-caption text-text-muted">{label} · {seconds.toFixed(1)}s{calls > 0 ? ` · ${plural(calls, "call")}` : ""}</span>
                  </div>
                  <p className="mt-1 break-words text-small text-text-muted">{step.outcome}</p>
                </div>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="mt-4 text-small text-text-muted">No steps were reported.</p>
      )}
    </details>
  );
}
