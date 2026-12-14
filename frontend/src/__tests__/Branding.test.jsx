import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { ENTRY_STORAGE_KEY } from "../App.jsx";
import Header from "../components/Header.jsx";
import { fetchOptions } from "../api.js";

vi.mock("../api.js", () => ({ fetchOptions: vi.fn(), streamPlan: vi.fn() }));

afterEach(() => window.history.pushState({}, "", "/"));

beforeEach(() => sessionStorage.setItem(ENTRY_STORAGE_KEY, "1"));

describe("branding", () => {
  it("shows the Cairn name next to a three-stone mark that links home", () => {
    render(<Header />);
    const link = screen.getByRole("link", { name: "Cairn" });
    expect(link.getAttribute("href")).toBe("/");
    const mark = link.querySelector("svg");
    expect(mark.getAttribute("aria-hidden")).toBe("true");
    expect(mark.querySelectorAll("rect")).toHaveLength(3);
  });

  it("shows the tagline, supporting line and footer credits on the planner page", () => {
    fetchOptions.mockReturnValue(new Promise(() => {}));
    render(<App />);
    expect(screen.getByRole("heading", { level: 1, name: "Trip plans with guide notes and clear costs." })).toBeTruthy();
    expect(screen.getByText("Itineraries built from travel guides, balanced against your budget and travel times.")).toBeTruthy();
    const footer = document.querySelector("footer");
    expect(footer.textContent).toContain("Travel text from Wikivoyage (CC BY-SA).");
    expect(footer.textContent).toContain("Map © OpenStreetMap contributors.");
    expect(footer.textContent).toContain("Weather by Open-Meteo. Costs are estimates.");
    expect(screen.getByRole("link", { name: "Wikivoyage" }).getAttribute("href")).toBe("https://en.wikivoyage.org/");
    expect(screen.getByRole("link", { name: "OpenStreetMap contributors" }).getAttribute("href")).toBe("https://www.openstreetmap.org/copyright");
    expect(screen.getByRole("link", { name: "Open-Meteo" }).getAttribute("href")).toBe("https://open-meteo.com/");
  });

  it("renders a not-found page for unknown paths", () => {
    window.history.pushState({}, "", "/missing-page");
    render(<App />);
    expect(screen.getByRole("heading", { level: 1, name: "Page not found" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Plan a trip" }).getAttribute("href")).toBe("/");
    expect(document.title).toBe("Page not found · Cairn");
    expect(fetchOptions).not.toHaveBeenCalled();
  });
});
