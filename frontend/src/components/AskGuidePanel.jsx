import { useEffect, useState } from "react";
import { askGuide } from "../api.js";
import SourceBadge from "./SourceBadge.jsx";

const MODE_LABELS = {
  model: "Cited from the guide",
  extractive: "From the guide",
  not_covered: "Not covered in the guides",
};

export default function AskGuidePanel({ destination }) {
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setQuestion("");
    setResult(null);
    setError("");
    setLoading(false);
  }, [destination]);

  const submitQuestion = async (event) => {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || loading || !destination) return;
    setLoading(true);
    setError("");
    const outcome = await askGuide(destination, trimmed);
    setLoading(false);
    if (!outcome?.ok || !outcome.data) {
      setError(outcome?.message || "Could not answer that question right now. Please try again.");
      return;
    }
    setResult(outcome.data);
  };

  const modeLabel = result ? (MODE_LABELS[result.mode] || MODE_LABELS.extractive) : "";
  const isNotCovered = result?.mode === "not_covered";

  return (
    <section aria-labelledby="ask-guide-heading" className="rounded-card bg-surface p-4 shadow-1 sm:p-6">
      <h3 id="ask-guide-heading" className="text-h3 text-text">Ask the guide</h3>
      <p id="ask-guide-hint" className="mt-1 text-small text-text-muted">
        Ask a travel question answered from the destination guides.
      </p>

      <form className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-start" onSubmit={submitQuestion} noValidate>
        <div className="min-w-0 flex-1">
          <label htmlFor="ask-guide-question" className="sr-only">Ask the guide</label>
          <input
            id="ask-guide-question"
            type="text"
            maxLength={300}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="Ask about sights, food, getting around, or local tips"
            aria-describedby="ask-guide-hint"
            className="block min-h-11 w-full rounded-control border border-border-strong bg-surface px-3 text-body text-text transition-colors duration-(--duration-press) ease-standard hover:border-text focus:border-primary"
          />
        </div>
        <button
          type="submit"
          disabled={!question.trim() || loading}
          className="inline-flex min-h-11 shrink-0 items-center justify-center rounded-control bg-primary px-4 text-small font-semibold text-on-primary transition-colors duration-(--duration-press) ease-standard hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-60"
        >
          {loading ? "Checking guide..." : "Ask"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-4 rounded-control border border-danger bg-danger-soft p-3 text-small text-danger">
          {error}
        </p>
      )}

      {result && (
        <div aria-live="polite" className="mt-4 rounded-control border border-border bg-bg p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center rounded-pill px-3 py-1 text-caption font-semibold ${
                isNotCovered ? "bg-warning-soft text-warning" : "bg-primary-soft text-primary"
              }`}
            >
              {modeLabel}
            </span>
          </div>
          <p className="mt-3 max-w-prose break-words text-body text-text">{result.answer}</p>
          {Array.isArray(result.citations) && result.citations.length > 0 && (
            <div className="mt-4 flex flex-wrap gap-2" aria-label="Guide citations">
              {result.citations.map((citation, index) => (
                <SourceBadge key={index} source={citation} />
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
