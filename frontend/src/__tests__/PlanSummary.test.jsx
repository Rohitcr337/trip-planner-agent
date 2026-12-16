import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import PlanSummary from "../components/PlanSummary.jsx";

const source = { source_name: "Wikivoyage", source_url: "https://en.wikivoyage.org/wiki/Jaipur", section: "See" };
const stop = { name: "Amber Fort", area: "Amer", time_slot: "morning", duration_minutes: 60, est_cost_inr: 500, notes: "Visit the fort.", sources: [source], unverified: false, excerpt: "A short guide quote." };
const draft = { city: "Jaipur", days: [{ day: 1, date: "2026-12-01", stops: [stop] }], total_est_cost_inr: 500, assumptions: [] };
const request = { destination: "Jaipur", days: 2, budget: 10000, start_date: "2026-12-01", diet: "any", with_children: false, interests: ["history"] };
const result = {
  draft,
  cost_breakdown: { stops_inr: 500, transport_meals_inr: 1000, stay_inr: 500, estimate_inr: 2000, budget_inr: 10000, complete: true },
  checks: [],
  unresolved: [],
  weather_status: { available: true },
  costs_are_estimates: true,
};

function headsUp() {
  return within(screen.getByText("Heads-up").closest("div"));
}

describe("PlanSummary heads-up", () => {
  it("shows no heads-up for a clean plan", () => {
    render(<PlanSummary request={request} result={result} readOnly />);
    expect(screen.queryByText("Heads-up")).toBeNull();
    expect(screen.queryByText("Reviewed for budget and routes")).toBeNull();
  });

  it("lists each condition that needs attention in plain words", () => {
    const attention = {
      ...result,
      cost_breakdown: { ...result.cost_breakdown, estimate_inr: 12000 },
      draft: {
        ...draft,
        assumptions: ["Our guides list few vegetarian-specific places here; check menus before you go."],
        days: [{ ...draft.days[0], stops: [stop, { ...stop, name: "Night market", sources: [], unverified: true }] }],
      },
      checks: [{ name: "preferences", passed: false, reason: "Day 1, Night market may include meat." }],
      unresolved: ["One stop has no guide note."],
      notice: "Little guide material was found for this request, so suggestions are unverified",
      weather_status: { available: false, reason: "Outside the forecast window" },
      multi_agent: { mode: "multi_agent", agent_status: "fallback" },
    };
    render(<PlanSummary request={{ ...request, diet: "vegetarian" }} result={attention} readOnly />);
    const block = headsUp();
    for (const text of [
      "Over budget by ₹2,000",
      "1 stop is not in our guides",
      "The forecast only covers the next 16 days, so we could not check the weather for your dates.",
      "Our guides list few vegetarian-specific places here; check menus before you go.",
      "Day 1, Night market may include meat.",
      "One stop has no guide note.",
      "Little guide material was found for this request, so some places may not be in our guides.",
      "Team review could not finish, so we used standard planning.",
    ]) {
      expect(block.getByText(text)).toBeTruthy();
    }
    expect(screen.queryByText("Reviewed for budget and routes")).toBeNull();
  });

  it("shows the team-review chip only after team review ran", () => {
    const reviewed = { ...result, multi_agent: { mode: "multi_agent", agent_status: "completed" } };
    render(<PlanSummary request={request} result={reviewed} readOnly />);
    expect(screen.getByText("Reviewed for budget and routes")).toBeTruthy();
  });

  it("shows Family-friendly once when children are included", () => {
    render(<PlanSummary request={{ ...request, with_children: true }} result={result} readOnly />);
    expect(screen.getAllByText("Family-friendly")).toHaveLength(1);
  });

  it("shows the preview chip inside the header when demo is true", () => {
    render(<PlanSummary request={request} result={{ ...result, demo: true }} readOnly />);
    expect(screen.getByText("Preview · sample data")).toBeTruthy();
  });

  it("shows the limited-guide-content line only when the backend marks short days", () => {
    render(<PlanSummary request={request} result={{ ...result, short_days: true }} readOnly />);
    expect(screen.getByText("Some days have fewer stops than your pace suggests because our guides have limited content here.")).toBeTruthy();
  });
});
