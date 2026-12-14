import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { ENTRY_STORAGE_KEY } from "../App.jsx";
import { fetchMe, fetchOptions, loginAccount, logoutAccount, registerAccount, streamPlan } from "../api.js";
import { clearSession, setSession } from "../auth.js";

vi.mock("../api.js", () => ({
  approveTrip: vi.fn(), createTrip: vi.fn(), deleteTrip: vi.fn(), fetchMe: vi.fn(), fetchOptions: vi.fn(), fetchTrip: vi.fn(),
  listTrips: vi.fn(), loginAccount: vi.fn(), logoutAccount: vi.fn(), registerAccount: vi.fn(), streamPlan: vi.fn(),
}));

const options = {
  cities: ["Jaipur", "Chennai", "Goa"],
  destinations: [{ name: "Jaipur", lat: 26.9, lon: 75.8 }, { name: "Chennai", lat: 13.1, lon: 80.3 }, { name: "Goa", lat: 15.5, lon: 73.8 }],
  styles: ["relaxed", "packed"], day_range: { min: 1, max: 7 }, interest_suggestions: ["history"],
  demo_mode: false, login_required: true,
};

beforeEach(() => {
  clearSession();
  sessionStorage.clear();
  window.location.hash = "";
  vi.clearAllMocks();
  fetchOptions.mockResolvedValue({ ok: true, options });
  fetchMe.mockResolvedValue({ ok: false });
  loginAccount.mockResolvedValue({ ok: true, data: { token: "entry-token", user: { id: 1, email: "person@example.com" } } });
  registerAccount.mockResolvedValue({ ok: true, data: { token: "entry-token", user: { id: 1, email: "person@example.com" } } });
  logoutAccount.mockResolvedValue({ ok: true });
});
afterEach(() => { cleanup(); clearSession(); sessionStorage.clear(); window.location.hash = ""; });

async function continueToPlanner() {
  fireEvent.click(await screen.findByRole("button", { name: "Continue as guest" }));
  await screen.findByRole("combobox", { name: "Destination" });
}

async function fillPlan() {
  fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Jaipur" } });
  fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "10000" } });
  fireEvent.click(screen.getByRole("button", { name: "History" }));
}

describe("entry screen", () => {
  it("shows the first-visit actions and focuses the main action", async () => {
    render(<App />);
    const guest = await screen.findByRole("button", { name: "Continue as guest" });
    const entry = screen.getByRole("region", { name: "Trip plans with guide notes and clear costs." });
    expect(within(entry).getByRole("heading", { name: "Trip plans with guide notes and clear costs." })).toBeTruthy();
    expect(within(entry).getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(within(entry).getByRole("button", { name: "Create account" })).toBeTruthy();
    expect(document.activeElement).toBe(guest);
    expect(sessionStorage.getItem(ENTRY_STORAGE_KEY)).toBeNull();
    guest.focus();
    expect(document.activeElement).toBe(guest);
  });

  it("continues as a guest and remembers the choice for this tab session", async () => {
    render(<App />);
    await continueToPlanner();
    expect(sessionStorage.getItem(ENTRY_STORAGE_KEY)).toBe("1");
    expect(screen.getByRole("heading", { name: "Plan your trip" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Continue as guest" })).toBeNull();
  });

  it("asks guests to sign in before live planning", async () => {
    render(<App />);
    await continueToPlanner();
    await fillPlan();
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Sign in to plan with the live model.");
    expect(streamPlan).not.toHaveBeenCalled();
  });

  it("lets a guest plan freely in demo mode", async () => {
    fetchOptions.mockResolvedValue({ ok: true, options: { ...options, demo_mode: true, login_required: false } });
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({
      type: "result", data: { draft: { city: "Jaipur", days: [], assumptions: [] }, city_center: { lat: 26.9, lon: 75.8 }, cost_breakdown: { complete: false, stops_inr: 0, budget_inr: 10000, transport_meals_inr: null, stay_inr: null }, checks: [], revisions: 0, unresolved: [], costs_are_estimates: true, demo: true },
    }));
    render(<App />);
    await continueToPlanner();
    await fillPlan();
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    expect(await screen.findByRole("button", { name: "Save plan" })).toBeTruthy();
    expect(streamPlan).toHaveBeenCalledOnce();
  });

  it("opens account creation from the entry screen", async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("heading", { name: "Create account" })).toBeTruthy();
  });

  it("skips the entry screen when an existing session is signed in", async () => {
    setSession("saved-token");
    fetchMe.mockResolvedValue({ ok: true, data: { id: 1, email: "person@example.com" } });
    render(<App />);
    expect(await screen.findByRole("button", { name: "person@example.com" })).toBeTruthy();
    expect(await screen.findByRole("combobox", { name: "Destination" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Continue as guest" })).toBeNull();
  });

  it("returns to the entry screen when switching accounts", async () => {
    setSession("saved-token");
    fetchMe.mockResolvedValue({ ok: true, data: { id: 1, email: "person@example.com" } });
    render(<App />);
    const account = await screen.findByRole("button", { name: "person@example.com" });
    fireEvent.click(account);
    fireEvent.click(screen.getByRole("menuitem", { name: "Switch account" }));
    expect(await screen.findByRole("button", { name: "Continue as guest" })).toBeTruthy();
    expect(sessionStorage.getItem(ENTRY_STORAGE_KEY)).toBeNull();
    expect(logoutAccount).toHaveBeenCalledOnce();
  });
});
