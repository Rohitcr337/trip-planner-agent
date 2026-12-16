import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TripForm, { validateTrip } from "../components/TripForm.jsx";
import { fetchOptions, parseTripDescription } from "../api.js";
import { PREFERENCES_STORAGE_KEY } from "../preferences.js";

vi.mock("../api.js", () => ({ fetchOptions: vi.fn(), parseTripDescription: vi.fn() }));

const options = { cities: ["Jaipur", "Chennai", "Goa"], destinations: [{ name: "Jaipur", lat: 26.9, lon: 75.8 }, { name: "Chennai", lat: 13.1, lon: 80.3 }, { name: "Goa", lat: 15.5, lon: 73.8 }], styles: ["relaxed", "packed"], day_range: { min: 1, max: 7 }, forecast_window: { start: "2026-11-24", end: "2026-12-09" }, interest_suggestions: ["history", "food"] };
const validValues = { destination: "Jaipur", days: "3", budget: "15000", interests: ["history"], otherInterests: "", style: "relaxed", startDate: "", withChildren: false, diet: "any" };

beforeEach(() => {
  localStorage.clear();
  fetchOptions.mockResolvedValue({ ok: true, options });
  parseTripDescription.mockResolvedValue({ ok: false, message: "Unavailable" });
});
afterEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});

async function openDescription() {
  fireEvent.click(screen.getByRole("button", { name: "Describe your trip" }));
}

describe("validation", () => {
  it.each([0, 8, 1.5, "", "no", Infinity])("rejects invalid days %s", (days) => {
    expect(validateTrip({ ...validValues, days }, options).errors.days).toBeTruthy();
  });

  it.each([0, -1, "", "NaN", Infinity])("rejects invalid budget %s", (budget) => {
    expect(validateTrip({ ...validValues, budget }, options).errors.budget).toBeTruthy();
  });

  it.each([1, 7])("accepts the day boundary %s", (days) => {
    expect(validateTrip({ ...validValues, days }, options).request.days).toBe(days);
  });

  it("requires a supported city, an interest and a supported pace", () => {
    const outcome = validateTrip({ ...validValues, destination: "Delhi", interests: [], style: "fast" }, options);
    expect(Object.keys(outcome.errors)).toEqual(["destination", "interests", "style"]);
    expect(outcome.request).toBeNull();
  });

  it("accepts and deduplicates comma-separated custom interests", () => {
    const outcome = validateTrip({ ...validValues, otherInterests: " History, street art, , cycling, Street Art " }, options);
    expect(outcome.request.interests).toEqual(["history", "street art", "cycling"]);
    expect(outcome.request.start_date).toBeNull();
  });

  it("accepts a real optional ISO date, but rejects an impossible date", () => {
    expect(validateTrip({ ...validValues, startDate: "2027-02-28" }, options).request.start_date).toBe("2027-02-28");
    expect(validateTrip({ ...validValues, startDate: "2027-02-30" }, options).errors.startDate).toBeTruthy();
  });

  it("includes dietary and family preferences in the request", () => {
    const outcome = validateTrip({ ...validValues, withChildren: true, diet: "vegetarian" }, options);
    expect(outcome.request.with_children).toBe(true);
    expect(outcome.request.diet).toBe("vegetarian");
    expect(validateTrip(validValues, options).request).toMatchObject({ with_children: false, diet: "any" });
  });

  it("adds the team review mode only when it is selected", () => {
    const available = { ...options, multi_agent_available: true };
    expect(validateTrip(validValues, available).request.mode).toBeUndefined();
    expect(validateTrip({ ...validValues, planningMode: "multi_agent" }, available).request.mode).toBe("multi_agent");
  });
});

describe("TripForm", () => {
  it("groups the form with helper text and keeps the description collapsed", async () => {
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByLabelText("Start date");
    expect(screen.getByRole("heading", { name: "Where and when" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Your trip" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Preferences" })).toBeTruthy();
    expect(screen.getByText("Choose your destination and an optional start date.")).toBeTruthy();
    expect(screen.getByText("Set your budget, trip length and pace.")).toBeTruthy();
    expect(screen.getByText("Pick interests and any food or family needs.")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Describe your trip" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Describe your trip" }));
    expect(screen.getByRole("textbox", { name: "Describe your trip" })).toBeTruthy();
  });

  it("fills suggested fields for review without starting a plan", async () => {
    const onSubmit = vi.fn();
    const onAvoidChange = vi.fn();
    parseTripDescription.mockResolvedValue({ ok: true, data: {
      request: { destination: "Goa", days: 2, budget: 25000, interests: ["food", "cycling"], style: "packed", start_date: "2026-12-03", avoid: ["Example Fort"], with_children: true, diet: "vegetarian" },
      missing: [], mode: "rules", message: null,
    } });
    render(<TripForm onSubmit={onSubmit} onAvoidChange={onAvoidChange} />);
    await screen.findByLabelText("Start date");
    await openDescription();
    fireEvent.change(screen.getByRole("textbox", { name: "Describe your trip" }), { target: { value: "Two days, a budget, and food" } });
    fireEvent.click(screen.getByRole("button", { name: "Fill the form" }));
    await waitFor(() => expect(screen.getByLabelText("Days").value).toBe("2"));
    expect(screen.getByLabelText("Destination").value).toBe("Goa");
    expect(screen.getByLabelText("Budget (INR)").value).toBe("25000");
    expect(screen.getByRole("button", { name: "Food" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByLabelText("Other interests").value).toBe("cycling");
    expect(screen.getByLabelText("Packed").checked).toBe(true);
    expect(screen.getByLabelText("Start date").value).toBe("2026-12-03");
    expect(screen.getByLabelText("Vegetarian").checked).toBe(true);
    expect(screen.getByRole("switch", { name: "Travelling with children" }).getAttribute("aria-checked")).toBe("true");
    expect(onAvoidChange).toHaveBeenCalledWith(["Example Fort"]);
    expect(screen.getByRole("status").textContent).toMatch(/review them before planning/i);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("shows which fields the description could not identify", async () => {
    parseTripDescription.mockResolvedValue({ ok: true, data: {
      request: { destination: null, days: null, budget: null, interests: [], style: null, start_date: null, avoid: [] },
      missing: ["destination", "days", "budget", "interests", "style"], mode: "rules", message: null,
    } });
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByLabelText("Start date");
    await openDescription();
    fireEvent.change(screen.getByRole("textbox", { name: "Describe your trip" }), { target: { value: "A short idea" } });
    fireEvent.click(screen.getByRole("button", { name: "Fill the form" }));
    expect((await screen.findByRole("status")).textContent).toContain("Could not find: destination, days, budget, interests, style.");
  });

  it("shows a friendly description parsing error", async () => {
    parseTripDescription.mockResolvedValue({ ok: false, message: "Please try again." });
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByLabelText("Start date");
    await openDescription();
    fireEvent.change(screen.getByRole("textbox", { name: "Describe your trip" }), { target: { value: "Some trip" } });
    fireEvent.click(screen.getByRole("button", { name: "Fill the form" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Please try again.");
  });

  it("shows the forecast window on the start date input", async () => {
    render(<TripForm onSubmit={vi.fn()} />);
    const date = await screen.findByLabelText("Start date");
    expect(date.min).toBe(options.forecast_window.start);
    expect(date.max).toBe("2026-12-07");
    expect(screen.getByText(/Forecast covers trips that end by 9 Dec 2026/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "5" } });
    expect(date.max).toBe("2026-12-05");
    fireEvent.change(date, { target: { value: "2026-12-06" } });
    expect(screen.getByRole("status").textContent).toMatch(/outside the forecast window/i);
  });

  it("accepts dates outside either side of the forecast window with a calm warning", async () => {
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    await screen.findByLabelText("Start date");
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Goa" } });
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "12000" } });
    fireEvent.click(screen.getByRole("button", { name: "Food" }));
    const date = screen.getByLabelText("Start date");
    for (const outsideDate of ["2026-11-23", "2026-12-10"]) {
      fireEvent.change(date, { target: { value: outsideDate } });
      expect(screen.getByRole("status").textContent).toMatch(/outside the forecast window/i);
      expect(date.getAttribute("aria-invalid")).toBe("false");
      fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
      expect(onSubmit.mock.calls.at(-1)[0].start_date).toBe(outsideDate);
    }
  });

  it("loads options and presents a linked, focused error summary", async () => {
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    const submit = await screen.findByRole("button", { name: "Plan my trip" });
    fireEvent.click(submit);
    const summary = screen.getByRole("alert");
    await waitFor(() => expect(document.activeElement).toBe(summary));
    expect(screen.getByRole("link", { name: /Destination: Choose a destination from the list/ }).getAttribute("href")).toBe("#trip-destination");
    fireEvent.click(screen.getByRole("link", { name: /Destination: Choose a destination from the list/ }));
    expect(document.activeElement).toBe(screen.getByLabelText("Destination"));
    expect(screen.getByLabelText("Budget (INR)").getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText(/Total per person, in INR/)).toBeTruthy();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("submits a structured request, combining selected and custom interests", async () => {
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    await screen.findByRole("button", { name: "Plan my trip" });
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Goa" } });
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "12000" } });
    fireEvent.click(screen.getByRole("button", { name: "Food" }));
    expect(screen.getByRole("button", { name: "Food" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.change(screen.getByLabelText("Other interests"), { target: { value: "cycling" } });
    fireEvent.click(screen.getByLabelText("Packed"));
    fireEvent.change(screen.getByLabelText("Start date"), { target: { value: "2026-12-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    expect(onSubmit).toHaveBeenCalledWith({ destination: "Goa", days: 2, budget: 12000, interests: ["food", "cycling"], style: "packed", start_date: "2026-12-01", with_children: false, diet: "any" }, options);
  });

  it("submits vegetarian and family preferences", async () => {
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    await screen.findByRole("button", { name: "Plan my trip" });
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Jaipur" } });
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "9000" } });
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    fireEvent.click(screen.getByLabelText("Vegetarian"));
    fireEvent.click(screen.getByRole("switch", { name: "Travelling with children" }));
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ with_children: true, diet: "vegetarian" });
  });

  it("can deselect an interest and submit custom interests alone", async () => {
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    await screen.findByRole("button", { name: "Plan my trip" });
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Chennai" } });
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "5000" } });
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    fireEvent.click(screen.getByRole("button", { name: "History" }));
    fireEvent.change(screen.getByLabelText("Other interests"), { target: { value: "art" } });
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    expect(onSubmit.mock.calls[0][0].interests).toEqual(["art"]);
  });

  it("keeps team review inside Advanced and submits its mode", async () => {
    fetchOptions.mockResolvedValue({ ok: true, options: { ...options, multi_agent_available: true } });
    const onSubmit = vi.fn();
    render(<TripForm onSubmit={onSubmit} />);
    await screen.findByLabelText("Start date");
    expect(screen.queryByLabelText("Team review (beta)")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    fireEvent.click(screen.getByLabelText("Team review (beta)"));
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Goa" } });
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "12000" } });
    fireEvent.click(screen.getByRole("button", { name: "Food" }));
    fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
    expect(onSubmit.mock.calls[0][0].mode).toBe("multi_agent");
  });

  it("hides Advanced when team review is unavailable", async () => {
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByLabelText("Start date");
    expect(screen.queryByRole("button", { name: "Advanced" })).toBeNull();
    expect(screen.queryByLabelText("Team review (beta)")).toBeNull();
  });

  it("disables controls and shows Planning... while planning", async () => {
    render(<TripForm planning />);
    const button = await screen.findByRole("button", { name: "Planning..." });
    expect(button.disabled).toBe(true);
    expect(screen.getByLabelText("Destination").closest("fieldset").disabled).toBe(true);
  });

  it("shows an options error and retries", async () => {
    fetchOptions.mockResolvedValueOnce({ ok: false, message: "Offline" });
    render(<TripForm />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("Offline")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("button", { name: "Plan my trip" });
    expect(fetchOptions).toHaveBeenCalledTimes(2);
  });

  it("loads remembered preferences and clears them", async () => {
    localStorage.setItem(PREFERENCES_STORAGE_KEY, JSON.stringify({
      destination: "Goa",
      days: "2",
      budget: "25000",
      interests: ["food"],
      otherInterests: "cycling",
      style: "packed",
      startDate: "2026-12-03",
      withChildren: true,
      diet: "vegetarian",
      planningMode: "workflow",
    }));
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByLabelText("Start date");
    expect(screen.getByLabelText("Destination").value).toBe("Goa");
    expect(screen.getByLabelText("Days").value).toBe("2");
    expect(screen.getByLabelText("Budget (INR)").value).toBe("25000");
    expect(screen.getByRole("button", { name: "Food" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByLabelText("Other interests").value).toBe("cycling");
    expect(screen.getByLabelText("Packed").checked).toBe(true);
    expect(screen.getByLabelText("Start date").value).toBe("2026-12-03");
    expect(screen.getByLabelText("Vegetarian").checked).toBe(true);
    expect(screen.getByRole("switch", { name: "Travelling with children" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByLabelText("Remember my preferences on this device").checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(localStorage.getItem(PREFERENCES_STORAGE_KEY)).toBeNull();
    expect(screen.getByLabelText("Remember my preferences on this device").checked).toBe(false);
    expect(screen.getByLabelText("Budget (INR)").value).toBe("");
  });

  it("stores only form values when remembering is enabled", async () => {
    render(<TripForm onSubmit={vi.fn()} />);
    await screen.findByRole("button", { name: "Plan my trip" });
    fireEvent.click(screen.getByLabelText("Remember my preferences on this device"));
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "22222" } });
    fireEvent.change(screen.getByLabelText("Other interests"), { target: { value: "street art" } });
    await waitFor(() => {
      const stored = JSON.parse(localStorage.getItem(PREFERENCES_STORAGE_KEY));
      expect(stored.budget).toBe("22222");
      expect(stored.otherInterests).toBe("street art");
      expect(stored.diet).toBe("any");
      expect(stored.withChildren).toBe(false);
    });
    expect(localStorage.getItem(PREFERENCES_STORAGE_KEY)).not.toContain("token");
    expect(localStorage.getItem(PREFERENCES_STORAGE_KEY)).not.toContain("@");
  });
});
