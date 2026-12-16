import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import ItineraryTimeline from "../components/ItineraryTimeline.jsx";
import SourceBadge from "../components/SourceBadge.jsx";

const source = { source_name: "Wikivoyage", source_url: "https://en.wikivoyage.org/wiki/Jaipur", section: "See > Forts" };
const stop = { name: "Amber Fort", area: "Amer", time_slot: "morning", duration_minutes: 90, est_cost_inr: 500, notes: "Check opening times.", sources: [source], unverified: false };
const draft = { city: "Jaipur", days: [{ day: 1, date: "2026-12-01", stops: [stop, { ...stop, name: "Guide passage", est_cost_inr: 100, sources: [], unverified: true }], weather_note: "Weather is unavailable." }], total_est_cost_inr: 600, assumptions: ["Stop costs are estimates."] };

beforeEach(() => window.localStorage.clear());

describe("ItineraryTimeline", () => {
  it("renders days, stop details, totals, weather and assumptions", () => {
    render(<ItineraryTimeline draft={draft} status="complete" />);
    expect(screen.getByRole("heading", { name: "Day 1", level: 3 })).toBeTruthy();
    expect(screen.getByText("1 Dec 2026")).toBeTruthy();
    const card = screen.getByRole("article", { name: "Amber Fort" });
    for (const text of ["Morning", "Amer", "1h 30m", "₹500 est.", "Check opening times."]) {
      expect(within(card).getByText(text)).toBeTruthy();
    }
    expect(screen.getByText("₹600", { exact: false })).toBeTruthy();
    expect(screen.getByText("Weather is unavailable.")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Weather for day 1" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Planning notes" })).toBeTruthy();
  });

  it("shows Free for a zero-cost stop", () => {
    const freeStop = { ...stop, name: "Beach", est_cost_inr: 0 };
    render(<ItineraryTimeline draft={{ ...draft, days: [{ ...draft.days[0], stops: [freeStop] }] }} status="complete" />);
    expect(within(screen.getByRole("article", { name: "Beach" })).getByText("Free")).toBeTruthy();
    expect(screen.queryByText("₹0 est.")).toBeNull();
  });

  it("hides sample notes and destination-equal areas", () => {
    const quiet = { ...stop, name: "Quiet Fort", notes: "Offline sample based on the retrieved passage; verify current details.", area: "Jaipur" };
    const blank = { ...stop, name: "Blank Note", notes: "", area: "" };
    render(<ItineraryTimeline draft={{ ...draft, days: [{ ...draft.days[0], stops: [quiet, blank] }] }} status="complete" />);
    expect(screen.queryByText(/Offline sample/)).toBeNull();
    expect(within(screen.getByRole("article", { name: "Quiet Fort" })).queryByText("Jaipur")).toBeNull();
    expect(within(screen.getByRole("article", { name: "Blank Note" })).queryByText("Amer")).toBeNull();
  });

  it("shows accessible rain and dry forecasts with temperatures and rainfall", () => {
    const weatherDraft = { ...draft, days: [
      { ...draft.days[0], day: 1, weather: { date: "2026-12-01", temp_max_c: 31, temp_min_c: 24, precip_mm: 12, rainy: true }, weather_note: "Rain likely (12 mm); indoor options preferred" },
      { ...draft.days[0], day: 2, weather: { date: "2026-12-02", temp_max_c: 30, temp_min_c: 22, precip_mm: 0, rainy: false }, weather_note: "Dry, 22 to 30 C" },
    ] };
    render(<ItineraryTimeline draft={weatherDraft} status="complete" />);
    fireEvent.click(screen.getByRole("button", { name: "All days" }));
    const rainy = screen.getByRole("group", { name: "Weather for day 1" });
    expect(within(rainy).getByLabelText("Rain likely")).toBeTruthy();
    expect(within(rainy).getByLabelText("Temperature 24 to 31 degrees Celsius")).toBeTruthy();
    expect(within(rainy).getByLabelText("Rainfall 12 millimetres")).toBeTruthy();
    expect(within(rainy).getByText("Rain likely")).toBeTruthy();
    expect(screen.getByText("Rain likely (12 mm); indoor options preferred")).toBeTruthy();
    const dry = screen.getByRole("group", { name: "Weather for day 2" });
    expect(within(dry).getByLabelText("Dry")).toBeTruthy();
    expect(within(dry).getByText("22 to 30 °C")).toBeTruthy();
    expect(within(dry).getByText("0 mm rain")).toBeTruthy();
    expect(screen.getByText("Dry, 22 to 30 C")).toBeTruthy();
  });

  it("numbers stops and renders only the short excerpt, not full source passages", () => {
    const excerpt = "A short description of the fort.";
    const detailed = { ...stop, excerpt, kind: "sight", passage_text: "This full passage must never be rendered." };
    const { rerender } = render(<ItineraryTimeline draft={{ ...draft, days: [{ ...draft.days[0], stops: [detailed] }] }} status="complete" />);
    expect(screen.getByLabelText("Stop 1").textContent).toBe("1");
    expect(screen.getByText(excerpt)).toBeTruthy();
    expect(screen.queryByText(detailed.passage_text)).toBeNull();
    rerender(<ItineraryTimeline draft={{ ...draft, days: [{ ...draft.days[0], stops: [{ ...detailed, excerpt: "A".repeat(200) + " hidden tail" }] }] }} status="complete" />);
    expect(screen.getByText(`${"A".repeat(200)}…`)).toBeTruthy();
    expect(screen.queryByText(/hidden tail/)).toBeNull();
  });

  it("shows the not-in-guides note only on the unverified stop", () => {
    render(<ItineraryTimeline draft={draft} status="complete" />);
    expect(within(screen.getByRole("article", { name: "Guide passage" })).getByText("Not in our guides: double-check this one.")).toBeTruthy();
    expect(within(screen.getByRole("article", { name: "Amber Fort" })).queryByText(/Not in our guides/)).toBeNull();
  });

  it("shows the estimates notice when the backend flag is true", () => {
    render(<ItineraryTimeline draft={draft} costsAreEstimates status="complete" />);
    expect(screen.getByText("Costs are estimates.")).toBeTruthy();
  });

  it("links out to each source with descriptive text and safe new-tab attributes", () => {
    render(<ItineraryTimeline draft={draft} status="complete" />);
    const link = screen.getByRole("link", { name: "Wikivoyage travel guide (opens in a new tab)" });
    expect(link.textContent).toContain("Wikivoyage");
    expect(link.getAttribute("href")).toBe(source.source_url);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("shows unresolved issues even when there is no draft", () => {
    render(<ItineraryTimeline status="complete" unresolved={["Budget is too low."]} />);
    expect(screen.getByText("No itinerary was drafted")).toBeTruthy();
    expect(screen.getByText("Budget is too low.")).toBeTruthy();
  });

  it("has idle, loading and empty-day states", () => {
    const { rerender } = render(<ItineraryTimeline />);
    expect(screen.getByText("Your next trip starts here")).toBeTruthy();
    rerender(<ItineraryTimeline status="planning" />);
    expect(screen.getByLabelText("Loading itinerary").getAttribute("aria-busy")).toBe("true");
    rerender(<ItineraryTimeline draft={{ ...draft, days: [{ ...draft.days[0], stops: [] }] }} status="complete" />);
    expect(screen.getByText("No stops were included for this day.")).toBeTruthy();
  });

  it("shows a muted evening free-time row only when the day has no evening stop", () => {
    const shortDay = {
      ...draft,
      days: [{ ...draft.days[0], stops: [stop, { ...stop, name: "Afternoon Walk", time_slot: "afternoon" }] }],
    };
    const { rerender } = render(<ItineraryTimeline draft={shortDay} status="complete" />);
    expect(screen.getByText("Evening: free time")).toBeTruthy();
    rerender(<ItineraryTimeline draft={{ ...shortDay, days: [{ ...shortDay.days[0], stops: [...shortDay.days[0].stops, { ...stop, name: "Night Market", time_slot: "evening" }] }] }} status="complete" />);
    expect(screen.queryByText("Evening: free time")).toBeNull();
  });
  it("switches to all days, defaults to compact, expands cards, and shows day load", () => {
    const twoDays = { ...draft, days: [draft.days[0], { ...draft.days[0], day: 2 }] };
    render(<ItineraryTimeline draft={twoDays} status="complete" />);
    expect(screen.getByText("2 stops, 3h 0m")).toBeTruthy();
    expect(screen.getByText("Light day")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "All days" }));
    expect(screen.getByRole("button", { name: "Compact" }).getAttribute("aria-pressed")).toBe("true");
    const card = screen.getAllByRole("article", { name: "Amber Fort" })[0];
    expect(within(card).queryByText("Check opening times.")).toBeNull();
    const chevron = within(card).getByRole("button", { name: "Expand Amber Fort" });
    expect(chevron.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(chevron);
    expect(within(card).getByText("Check opening times.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect(screen.getAllByText("Check opening times.").length).toBeGreaterThan(0);
    expect(window.localStorage.getItem("cairn_timeline_view")).toBe("all");
    expect(window.localStorage.getItem("cairn_timeline_density")).toBe("compact");
  });
});

it("does not turn unsafe source URLs into links", () => {
  render(<SourceBadge source={{ ...source, source_url: "javascript:alert(1)" }} />);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByText(/link unavailable/)).toBeTruthy();
});
