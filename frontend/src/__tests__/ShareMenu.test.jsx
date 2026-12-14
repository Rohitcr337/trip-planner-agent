import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ShareMenu from "../components/ShareMenu.jsx";

const request = { destination: "Jaipur", start_date: "2027-02-28" };
const result = {
  draft: {
    city: "Jaipur",
    days: [
      {
        day: 1,
        date: "2027-02-28",
        stops: [
          { name: "Amer Fort", area: "Amer", time_slot: "morning", duration_minutes: 120, est_cost_inr: 1200 },
          { name: "City Palace", area: "Pink City", time_slot: "afternoon", duration_minutes: 90, est_cost_inr: 1000 },
        ],
      },
    ],
  },
};

let writeText;
let createObjectURL;
let revokeObjectURL;
let capturedDownload;

beforeEach(() => {
  writeText = vi.fn().mockResolvedValue();
  Object.defineProperty(window.navigator, "clipboard", { value: { writeText }, configurable: true });
  window.print = vi.fn();
  createObjectURL = vi.fn(() => "blob:mock");
  revokeObjectURL = vi.fn();
  Object.defineProperty(URL, "createObjectURL", { value: createObjectURL, configurable: true });
  Object.defineProperty(URL, "revokeObjectURL", { value: revokeObjectURL, configurable: true });
  capturedDownload = "";
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function () {
    capturedDownload = this.download;
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function openMenu() {
  fireEvent.click(screen.getByRole("button", { name: "Share plan" }));
  return screen.getByRole("menu", { name: "Share options" });
}

describe("ShareMenu", () => {
  it("opens with a labelled menu and supports arrow keys and Escape", () => {
    render(<ShareMenu request={request} result={result} />);
    const button = screen.getByRole("button", { name: "Share plan" });
    fireEvent.keyDown(button, { key: "ArrowDown" });
    expect(screen.getByRole("menu", { name: "Share options" })).toBeTruthy();
    const items = screen.getAllByRole("menuitem");
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0], { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    fireEvent.keyDown(items[1], { key: "End" });
    expect(document.activeElement).toBe(items[2]);
    fireEvent.keyDown(items[2], { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("copies a readable itinerary as text", async () => {
    render(<ShareMenu request={request} result={result} />);
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Copy as text" }));
    expect(await screen.findByText("Itinerary copied.")).toBeTruthy();
    expect(writeText).toHaveBeenCalledOnce();
    expect(writeText.mock.calls[0][0]).toContain("Jaipur itinerary");
    expect(writeText.mock.calls[0][0]).toContain("Amer Fort");
  });

  it("opens the browser print dialog", () => {
    render(<ShareMenu request={request} result={result} />);
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Print or save as PDF" }));
    expect(window.print).toHaveBeenCalledOnce();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("downloads an .ics file when a start date exists", () => {
    render(<ShareMenu request={request} result={result} />);
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Add to calendar" }));
    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(capturedDownload).toBe("jaipur-plan.ics");
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock");
    expect(screen.getByText("Calendar file downloaded.")).toBeTruthy();
  });

  it("disables calendar export without a start date", () => {
    render(<ShareMenu request={{ destination: "Jaipur" }} result={{ draft: { days: [{ day: 1, stops: [{ name: "Amer Fort" }] }] } }} />);
    openMenu();
    const item = screen.getByRole("menuitem", { name: "Add to calendar" });
    expect(item.disabled).toBe(true);
  });
});
