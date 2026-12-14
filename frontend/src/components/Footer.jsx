export default function Footer() {
  return (
    <footer className="border-t border-border">
      <div className="mx-auto max-w-content px-4 py-6 sm:px-6">
        <p className="text-small text-text-muted">
          Travel text from{" "}
          <a href="https://en.wikivoyage.org/" target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2 hover:text-primary-hover">Wikivoyage</a>{" "}
          (CC BY-SA). Map ©{" "}
          <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2 hover:text-primary-hover">OpenStreetMap contributors</a>. Weather by{" "}
          <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2 hover:text-primary-hover">Open-Meteo</a>. Costs are estimates.
        </p>
      </div>
    </footer>
  );
}
