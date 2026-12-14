import { useEffect, useRef } from "react";
import { CairnMark } from "./Header.jsx";

export default function EntryScreen({ onContinueGuest, onSignIn, onCreateAccount }) {
  const mainActionRef = useRef(null);

  useEffect(() => {
    mainActionRef.current?.focus();
  }, []);

  return (
    <section
      aria-labelledby="entry-heading"
      className="mx-auto flex max-w-prose flex-col items-center py-12 text-center lg:py-20"
    >
      <CairnMark className="size-16 sm:size-20" />
      <h1
        id="entry-heading"
        className="mt-6 text-display-phone text-text sm:text-display"
      >
        Trip plans with guide notes and clear costs.
      </h1>
      <p className="mt-4 text-large text-text-muted">
        Itineraries built from travel guides, balanced against your budget and travel times.
      </p>

      <div className="mt-8 flex w-full max-w-sm flex-col gap-3 sm:mt-10">
        <button
          ref={mainActionRef}
          type="button"
          onClick={onContinueGuest}
          className="inline-flex min-h-11 items-center justify-center rounded-control bg-primary px-6 text-large font-semibold text-on-primary transition-colors duration-(--duration-press) ease-standard hover:bg-primary-hover focus:outline-hidden focus:ring-2 focus:ring-primary focus:ring-offset-2"
        >
          Continue as guest
        </button>
        <button
          type="button"
          onClick={onSignIn}
          className="inline-flex min-h-11 items-center justify-center rounded-control border border-border-strong bg-surface px-6 text-large font-semibold text-text transition-colors duration-(--duration-press) ease-standard hover:bg-surface-muted focus:outline-hidden focus:ring-2 focus:ring-primary focus:ring-offset-2"
        >
          Sign in
        </button>
        <button
          type="button"
          onClick={onCreateAccount}
          className="inline-flex min-h-11 items-center justify-center rounded-control border border-border-strong bg-surface px-6 text-large font-semibold text-text transition-colors duration-(--duration-press) ease-standard hover:bg-surface-muted focus:outline-hidden focus:ring-2 focus:ring-primary focus:ring-offset-2"
        >
          Create account
        </button>
      </div>
    </section>
  );
}
