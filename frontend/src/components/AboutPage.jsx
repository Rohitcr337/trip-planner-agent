export default function AboutPage() {
  return (
    <section className="mx-auto max-w-prose py-8 lg:py-12">
      <h1 className="text-display-phone text-text sm:text-display">How Cairn works</h1>
      <div className="mt-6 space-y-4 text-body text-text">
        <p>Cairn builds day-by-day trip plans from travel guides, then checks the draft against your budget, travel times, weather and the places you asked to avoid.</p>
        <p>Every stop links back to the guide it came from, so you can see why it is there. Costs are estimates, not live prices; confirm current prices and opening times before you book.</p>
        <p>The public preview uses sample plans so you can try the planner without an account. Saved sample plans are stored temporarily and may be reset.</p>
        <p>Guide text is from Wikivoyage contributors under CC BY-SA. Map tiles and place lookup use OpenStreetMap data by OpenStreetMap contributors. Weather comes from Open-Meteo.</p>
        <p>Cairn is a planning aid, not a guarantee. Guides can be incomplete or out of date, weather can change, and prices move; double-check anything marked as not in our guides.</p>
      </div>
    </section>
  );
}
