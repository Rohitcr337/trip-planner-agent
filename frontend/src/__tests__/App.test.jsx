import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App, { ENTRY_STORAGE_KEY, PREVIEW_NOTICE_STORAGE_KEY } from "../App.jsx";
import { fetchOptions, streamPlan, askGuide } from "../api.js";

vi.mock("../api.js", () => ({ fetchOptions: vi.fn(), streamPlan: vi.fn(), askGuide: vi.fn() }));
const options = { cities: ["Jaipur", "Chennai", "Goa"], destinations: [{ name: "Jaipur", lat: 26.9, lon: 75.8 }, { name: "Chennai", lat: 13.1, lon: 80.3 }, { name: "Goa", lat: 15.5, lon: 73.8 }], styles: ["relaxed", "packed"], day_range: { min: 1, max: 7 }, interest_suggestions: ["history", "food"] };
const draft = { city: "Jaipur", days: [{ day: 1, date: null, weather_note: null, stops: [{ name: "Amber Fort", area: "Amer", time_slot: "morning", duration_minutes: 90, est_cost_inr: 500, notes: "Verify details.", sources: [], unverified: true }] }], total_est_cost_inr: 500, assumptions: [] };
const locatedDraft = { ...draft, days: [{ ...draft.days[0], stops: [{ ...draft.days[0].stops[0], lat: 26.9855, lon: 75.8513 }] }] };
const result = { draft, city_center: { lat: 26.9124, lon: 75.7873 }, cost_breakdown: { stops_inr: 500, transport_meals_inr: 1000, stay_inr: 1000, estimate_inr: 2500, budget_inr: 10000, complete: true }, checks: [], revisions: 0, unresolved: [], costs_are_estimates: true, demo: true };
const locatedResult = { ...result, draft: locatedDraft };
const swappedResult = { ...result, draft: { ...draft, days: [{ ...draft.days[0], stops: [{ ...draft.days[0].stops[0], name: "City Palace" }] }] } };

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.setItem(ENTRY_STORAGE_KEY, "1");
  sessionStorage.removeItem(PREVIEW_NOTICE_STORAGE_KEY);
  fetchOptions.mockResolvedValue({ ok: true, options });
});

async function fillAndSubmit({ startDate } = {}) {
  await screen.findByRole("button", { name: "Plan my trip" });
  fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Jaipur" } });
  fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "10000" } });
  if (startDate) fireEvent.change(screen.getByLabelText("Start date"), { target: { value: startDate } });
  fireEvent.click(screen.getByRole("button", { name: "History" }));
  fireEvent.click(screen.getByRole("button", { name: "Plan my trip" }));
}

describe("App", () => {
  it("contains no destination name before the field is used", async () => {
    render(<App />);
    await screen.findByRole("combobox", { name: "Destination" });
    for (const name of options.cities) expect(document.body.textContent).not.toContain(name);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("does not show the preview notice on the entry screen", async () => {
    sessionStorage.removeItem(ENTRY_STORAGE_KEY);
    fetchOptions.mockResolvedValue({ ok: true, options: { ...options, demo_mode: true } });
    render(<App />);
    await screen.findByRole("button", { name: "Continue as guest" });
    expect(screen.queryByText("Sample plans from the public preview.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Close preview notice" })).toBeNull();
  });

  it("shows a dismissible preview notice on the planner in demo mode", async () => {
    fetchOptions.mockResolvedValue({ ok: true, options: { ...options, demo_mode: true } });
    render(<App />);
    expect(await screen.findByText("Sample plans from the public preview.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close preview notice" }));
    expect(screen.queryByText("Sample plans from the public preview.")).toBeNull();
    expect(sessionStorage.getItem(PREVIEW_NOTICE_STORAGE_KEY)).toBe("1");
    expect(localStorage.getItem(PREVIEW_NOTICE_STORAGE_KEY)).toBeNull();
  });

  it("does not show the preview notice outside demo mode", async () => {
    render(<App />);
    await screen.findByRole("combobox", { name: "Destination" });
    expect(screen.queryByText("Sample plans from the public preview.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Close preview notice" })).toBeNull();
  });

  it("shows a streamed error message and can retry", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => {
      onEvent({ type: "error", data: { message: "Planning failed. Please retry." } });
    }).mockImplementationOnce(async (_request, onEvent) => {
      onEvent({ type: "result", data: result });
    });
    render(<App />);
    await fillAndSubmit();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Planning failed. Please retry.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("heading", { name: "Amber Fort" });
    expect(streamPlan).toHaveBeenCalledTimes(2);
    expect(streamPlan.mock.calls[1][0]).toEqual(streamPlan.mock.calls[0][0]);
  });

  it("uses the real result fields, removes duplicate headings, hides finished progress, and always shows the map card", async () => {
    streamPlan.mockImplementation(async (_request, onEvent) => {
      onEvent({ type: "step", data: { name: "intake", message: "Trip details validated.", elapsed_seconds: 0.1 } });
      onEvent({ type: "result", data: result });
    });
    render(<App />);
    expect(screen.queryByText("Preview · sample data")).toBeNull();
    await fillAndSubmit();
    expect(await screen.findByText("Preview · sample data")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Amber Fort" })).toBeTruthy();
    expect(screen.getByText("Costs are estimates.")).toBeTruthy();
    expect(screen.getByText("Fits your budget")).toBeTruthy();
    expect(screen.getAllByRole("heading", { name: "Jaipur" })).toHaveLength(1);
    expect(screen.getByText(/₹2,500/)).toBeTruthy();
    expect(screen.queryByText("Revisions: 0")).toBeNull();
    expect(screen.queryByRole("button", { name: "Plan details" })).toBeNull();
    expect(screen.getByText("1 stop is not in our guides")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Planning progress" })).toBeNull();
    expect(screen.getByText("Plan ready")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Your route" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Map for day 1" })).toBeTruthy();
    expect(screen.getByRole("list", { name: "Places for day 1" })).toBeTruthy();
    expect(document.querySelectorAll("h1")).toHaveLength(1);
  });

  it("shows the map card when at least one stop has coordinates and hides the Plan ready chip after 3 seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: locatedResult }));
      render(<App />);
      await fillAndSubmit();
      expect(await screen.findByRole("region", { name: "Map for day 1" })).toBeTruthy();
      expect(screen.getByText("Plan ready")).toBeTruthy();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3100);
      });
      expect(screen.queryByText("Plan ready")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the team-review chip only after a completed team review", async () => {
    const multiAgent = {
      mode: "multi_agent",
      agent_status: "completed",
      agents: { budget: { proposals: 2 }, logistics: { proposals: 1 } },
      editor: { applied: 1, skipped: 1 },
      skipped: [{ id: "budget-2", reason: "keeps food coverage" }],
    };
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: { ...result, mode: "multi_agent", agent_status: "completed", multi_agent: multiAgent } }));
    render(<App />);
    await fillAndSubmit();
    await screen.findByRole("heading", { name: "Amber Fort" });
    expect(screen.getByText("Reviewed for budget and routes")).toBeTruthy();
    expect(screen.queryByText(/Budget review:/)).toBeNull();
    expect(screen.queryByText(/Editor:/)).toBeNull();
  });

  it("shows the calm fallback line when team review cannot finish", async () => {
    const multiAgent = { mode: "multi_agent", agent_status: "fallback", agents: {}, editor: {}, skipped: [] };
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: { ...result, mode: "multi_agent", agent_status: "fallback", multi_agent: multiAgent } }));
    render(<App />);
    await fillAndSubmit();
    await screen.findByRole("heading", { name: "Amber Fort" });
    expect(screen.getByText("Team review could not finish, so we used standard planning.")).toBeTruthy();
    expect(screen.queryByText("Reviewed for budget and routes")).toBeNull();
  });

  it("explains an unavailable forecast under the plan heading", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({
      type: "result",
      data: { ...result, weather_status: { available: false, reason: "Outside the forecast window" } },
    }));
    render(<App />);
    await fillAndSubmit({ startDate: "2026-12-01" });
    expect(await screen.findByText("The forecast only covers the next 16 days, so we could not check the weather for your dates.")).toBeTruthy();
    const summary = screen.getByRole("region", { name: "Plan summary" });
    expect(summary.textContent).toContain("Heads-up");
  });

  it("shows the calm notice line when little guide material was found", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({
      type: "result",
      data: { ...result, notice: "Little guide material was found for this request, so suggestions are unverified" },
    }));
    render(<App />);
    await fillAndSubmit();
    expect(await screen.findByText("Little guide material was found for this request, so some places may not be in our guides.")).toBeTruthy();
  });

  it("shows an infeasible-budget notice calmly without a save action", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({
      type: "result",
      data: {
        ...result,
        draft: null,
        notice: "This budget is below the estimated minimum of INR 1,300 for 2 days (transport, meals and a budget stay). Try fewer days or a higher budget.",
        minimum_budget_inr: 1300,
      },
    }));
    render(<App />);
    await fillAndSubmit();
    expect(await screen.findByText(/estimated minimum of ₹1,300/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve and save" })).toBeNull();
    expect(screen.getByText("No itinerary was drafted")).toBeTruthy();
  });

  it("maps error codes and hides Retry button when error is not retryable", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({
      type: "error",
      data: { code: "quota_reached", message: "Daily planning limit reached. Please try again tomorrow.", retryable: false },
    }));
    render(<App />);
    await fillAndSubmit();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Daily planning limit reached. Please try again tomorrow.");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("keeps previous plan visible when a subsequent plan errors", async () => {
    streamPlan
      .mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: result }))
      .mockImplementationOnce(async (_request, onEvent) => onEvent({
        type: "error",
        data: { code: "model_unavailable", message: "The planning model is temporarily unavailable. Please retry.", retryable: true },
      }));
    render(<App />);
    await fillAndSubmit();
    await screen.findByRole("heading", { name: "Amber Fort" });

    // The form stays visible in the first column; change the budget and update
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "12000" } });
    fireEvent.click(await screen.findByRole("button", { name: "Update plan" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The planning model is temporarily unavailable. Please retry.");
    // The previous plan's stop is still visible
    expect(screen.getByRole("heading", { name: "Amber Fort" })).toBeTruthy();
    // And retry button is available since retryable is true
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("shows planning skeletons and does not show the preview chip for a live result", async () => {
    let finish;
    streamPlan.mockImplementation((_request, onEvent) => new Promise((resolve) => {
      finish = () => { onEvent({ type: "result", data: { ...result, demo: false } }); resolve({ ok: true }); };
    }));
    render(<App />);
    await fillAndSubmit();
    expect(await screen.findByRole("button", { name: "Planning..." })).toBeTruthy();
    expect(screen.getByLabelText("Loading itinerary")).toBeTruthy();
    await act(async () => finish());
    await waitFor(() => expect(screen.getByRole("heading", { name: "Amber Fort" })).toBeTruthy());
    expect(screen.queryByText("Preview · sample data")).toBeNull();
  });

  it("swaps a stop, shows the avoid chip, and supports keyboard focus", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: result }))
      .mockImplementationOnce(async (request, onEvent) => {
        expect(request.avoid).toEqual(["Amber Fort"]);
        onEvent({ type: "result", data: swappedResult });
      });
    render(<App />);
    await fillAndSubmit();
    const swap = await screen.findByRole("button", { name: "Swap Amber Fort for another place" });
    swap.focus();
    expect(document.activeElement).toBe(swap);
    fireEvent.click(swap);
    expect(await screen.findByRole("heading", { name: "City Palace" })).toBeTruthy();
    expect(screen.getByText("Avoiding:")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop avoiding Amber Fort" })).toBeTruthy();
  });

  it("keeps the old plan and shows a friendly retry after a failed re-plan", async () => {
    streamPlan.mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "result", data: result }))
      .mockImplementationOnce(async (_request, onEvent) => onEvent({ type: "error", data: { message: "Daily limit reached. Please try again tomorrow." } }));
    render(<App />);
    await fillAndSubmit();
    fireEvent.click(await screen.findByRole("button", { name: "Swap Amber Fort for another place" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Daily limit reached");
    expect(screen.getByRole("heading", { name: "Amber Fort" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("keeps the form visible beside the plan and map, with draggable dividers and a layout menu", async () => {
    streamPlan.mockImplementation(async (_request, onEvent) => onEvent({ type: "result", data: result }));
    render(<App />);
    await fillAndSubmit();
    await screen.findByRole("heading", { name: "Amber Fort" });

    // The form column stays visible after planning, next to plan and map
    expect(screen.getByRole("heading", { name: "Plan your trip" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Your route" })).toBeTruthy();
    const first = screen.getByRole("separator", { name: "Resize form and plan columns" });
    const second = screen.getByRole("separator", { name: "Resize plan and map columns" });
    expect(first.getAttribute("aria-orientation")).toBe("vertical");
    expect(second.getAttribute("aria-orientation")).toBe("vertical");

    // Keyboard resizing moves the boundary and stays within the container
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(first.getAttribute("aria-valuenow")).not.toBe("24");
    const now = Number(first.getAttribute("aria-valuenow"));
    expect(now).toBeGreaterThan(0);
    expect(now).toBeLessThanOrEqual(100);

    // The layout menu applies a preset and resets
    fireEvent.click(screen.getByRole("button", { name: "Layout" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Wide plan" }));
    expect(window.localStorage.getItem("cairn_column_layout")).toContain("0.54");
    fireEvent.click(screen.getByRole("button", { name: "Layout" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Reset layout" }));
    expect(window.localStorage.getItem("cairn_column_layout")).toContain("0.44");

    // Updating the plan still works from the visible form
    fireEvent.change(screen.getByLabelText("Budget (INR)"), { target: { value: "12000" } });
    fireEvent.click(await screen.findByRole("button", { name: "Update plan" }));
    await waitFor(() => expect(streamPlan).toHaveBeenCalledTimes(2));
    expect(streamPlan.mock.calls[1][0].budget).toBe(12000);
  });

  it("shows the Ask the guide panel under the plan after a result arrives", async () => {
    streamPlan.mockImplementation(async (_request, onEvent) => onEvent({ type: "result", data: result }));
    askGuide.mockResolvedValueOnce({
      ok: true,
      data: {
        answer: "Amber Fort overlooks Maota Lake.",
        citations: [{ source_name: "Wikivoyage", source_url: "https://en.wikivoyage.org/wiki/Jaipur", section: "See", excerpt: "Amber Fort overlooks Maota Lake." }],
        mode: "answered",
      },
    });
    render(<App />);
    expect(screen.queryByRole("heading", { name: "Ask the guide" })).toBeNull();
    await fillAndSubmit();
    expect(await screen.findByRole("heading", { name: "Ask the guide" })).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask the guide" }), { target: { value: "Tell me about Amber Fort" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("From the guide")).toBeTruthy();
  });

  it("hides the Ask the guide panel when options disable it", async () => {
    fetchOptions.mockResolvedValue({ ok: true, options: { ...options, ask_guide_enabled: false } });
    streamPlan.mockImplementation(async (_request, onEvent) => onEvent({ type: "result", data: result }));
    render(<App />);
    await fillAndSubmit();
    expect(await screen.findByRole("heading", { name: "Amber Fort" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Ask the guide" })).toBeNull();
  });
});
