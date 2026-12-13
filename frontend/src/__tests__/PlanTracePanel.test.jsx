import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import PlanTracePanel from "../components/PlanTracePanel.jsx";

const trace = [
  { name: "retrieval", kind: "tool", outcome: "3 guide passages", seconds: 0.2, calls: 0 },
  { name: "draft", kind: "model", outcome: "1 days drafted with gemini", seconds: 2.5, calls: 1 },
  { name: "hard checks", kind: "code", outcome: "3 of 3 checks passed", seconds: 0.01, calls: 0 },
];

describe("PlanTracePanel", () => {
  it("is collapsible and shows each step with its outcome and the total calls", () => {
    const { container } = render(<PlanTracePanel trace={trace} />);
    const details = container.querySelector("details");
    expect(details.open).toBe(false);
    expect(screen.getByText("1 model call")).toBeTruthy();
    fireEvent.click(container.querySelector("summary"));
    expect(details.open).toBe(true);
    for (const step of trace) {
      expect(screen.getByText(step.name)).toBeTruthy();
      expect(screen.getByText(step.outcome)).toBeTruthy();
    }
    expect(screen.getByText("Tool · 0.2s")).toBeTruthy();
    expect(screen.getByText("Model · 2.5s · 1 call")).toBeTruthy();
    fireEvent.click(container.querySelector("summary"));
    expect(details.open).toBe(false);
  });

  it("falls back to a code step for an unknown kind and counts safely", () => {
    render(<PlanTracePanel trace={[{ name: "mystery", kind: "other", outcome: "unknown", seconds: 0, calls: 2 }]} />);
    expect(screen.getByText("2 model calls")).toBeTruthy();
    expect(screen.getByText("Code · 0.0s · 2 calls")).toBeTruthy();
  });

  it("handles an empty trace", () => {
    render(<PlanTracePanel />);
    expect(screen.getByText("0 model calls")).toBeTruthy();
    expect(screen.getByText("No steps were reported.")).toBeTruthy();
  });
});
