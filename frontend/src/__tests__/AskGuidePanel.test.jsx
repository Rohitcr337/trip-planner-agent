import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AskGuidePanel from "../components/AskGuidePanel.jsx";
import { askGuide } from "../api.js";

vi.mock("../api.js", () => ({ askGuide: vi.fn() }));

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
});

describe("AskGuidePanel", () => {
  it("renders extractive mode with 'From the guide' label and citation chips", async () => {
    askGuide.mockResolvedValueOnce({
      ok: true,
      data: {
        answer: "Amber Fort opens daily from 08:00 to 17:30.",
        citations: [
          {
            source_name: "Wikivoyage",
            source_url: "https://en.wikivoyage.org/wiki/Jaipur",
            section: "See",
            excerpt: "Amber Fort opens daily from 08:00 to 17:30.",
          },
        ],
        mode: "answered",
      },
    });

    render(<AskGuidePanel destination="Jaipur" />);
    const input = screen.getByRole("textbox", { name: "Ask the guide" });
    expect(input.getAttribute("maxLength")).toBe("300");
    fireEvent.change(input, { target: { value: "When does Amber Fort open?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("From the guide")).toBeTruthy();
    expect(screen.getByText("Amber Fort opens daily from 08:00 to 17:30.")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Wikivoyage: See/ })).toBeTruthy();
  });

  it("renders 'Not covered in the guides' label when mode is not_covered", async () => {
    askGuide.mockResolvedValueOnce({
      ok: true,
      data: {
        answer: "This question is not covered in the travel guides for Jaipur.",
        citations: [],
        mode: "not_covered",
      },
    });

    render(<AskGuidePanel destination="Jaipur" />);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask the guide" }), {
      target: { value: "Where can I rent ski gear?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("Not covered in the guides")).toBeTruthy();
    expect(screen.queryByLabelText("Guide citations")).toBeNull();
  });

  it("renders cited model answers and friendly errors", async () => {
    askGuide
      .mockResolvedValueOnce({
        ok: true,
        data: {
          answer: "City Palace is in the center of the Old City.",
          citations: [
            {
              source_name: "Wikivoyage",
              source_url: "https://en.wikivoyage.org/wiki/Jaipur",
              section: "See",
              excerpt: "City Palace sits in the center of the Old City.",
            },
          ],
          mode: "model",
        },
      })
      .mockResolvedValueOnce({
        ok: false,
        message: "The planner is unavailable right now (HTTP 503). Please retry.",
      });

    render(<AskGuidePanel destination="Jaipur" />);
    const input = screen.getByRole("textbox", { name: "Ask the guide" });

    fireEvent.change(input, { target: { value: "Where is City Palace?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("Cited from the guide")).toBeTruthy();
    expect(screen.getByText("City Palace is in the center of the Old City.")).toBeTruthy();

    fireEvent.change(input, { target: { value: "Another question?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Please retry.");
  });

  it("labels weak matches as closest and shows the hint", async () => {
    askGuide.mockResolvedValueOnce({
      ok: true,
      data: {
        answer: "Many visitors enjoy grilled snacks near the coast.",
        citations: [
          {
            source_name: "Fixture",
            source_url: "https://example.test/fixture",
            section: "Do",
            excerpt: "Many visitors enjoy grilled snacks near the coast.",
          },
        ],
        mode: "closest",
        hint: "This may not answer your question.",
      },
    });

    render(<AskGuidePanel destination="Chennai" />);
    fireEvent.change(screen.getByRole("textbox", { name: "Ask the guide" }), {
      target: { value: "best non veg foods in chennai" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("Closest match in the guide")).toBeTruthy();
    expect(screen.queryByText("From the guide")).toBeNull();
    expect(screen.getByText("This may not answer your question.")).toBeTruthy();
  });
});
