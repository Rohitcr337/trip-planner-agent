export default function Footer() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto flex max-w-content flex-wrap items-center justify-between gap-3 px-4 py-6 sm:px-6">
        <p className="text-small text-text-muted">Costs are estimates. Check details before you book. Weather data: Open-Meteo.</p>
        <a href="#/about" className="inline-flex min-h-11 items-center rounded-control px-2 text-small font-semibold text-primary underline underline-offset-2 hover:bg-primary-soft">How Cairn works</a>
      </div>
    </footer>
  );
}
