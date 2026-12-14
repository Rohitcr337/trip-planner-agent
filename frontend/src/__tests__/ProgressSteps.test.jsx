import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import ProgressSteps from "../components/ProgressSteps.jsx";

const step = (name) => ({ name, message: `${name} completed`, elapsed_seconds: 0.25 });

it("shows four friendly phases with one progress bar while planning", () => {
  const { container } = render(<ProgressSteps steps={[step("intake"), step("retrieve")]} status="planning" />);
  expect(screen.getByText("Finding places")).toBeTruthy();
  expect(screen.getByText("Checking weather and costs")).toBeTruthy();
  expect(screen.getByText("Building your days")).toBeTruthy();
  expect(screen.getByText("Final touches")).toBeTruthy();
  expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("0");
  expect(container.querySelector('[aria-live="polite"]').textContent).toBe("Finding places in progress.");
  expect(screen.queryByText("intake completed")).toBeNull();
  expect(screen.queryByText(/0\.3s/)).toBeNull();
});

it("maps workflow and team-review events to friendly phases", () => {
  const steps = ["intake", "retrieve", "fetch", "draft", "locate", "check", "revise", "multi_agent"].map(step);
  render(<ProgressSteps steps={steps} status="complete" />);
  expect(screen.getAllByText("Done")).toHaveLength(4);
  expect(screen.getByText("Finished")).toBeTruthy();
  expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("100");
  expect(screen.queryByText("Planning in progress")).toBeNull();
});

it("keeps agent-style events out of the technical step list", () => {
  render(<ProgressSteps steps={[step("budget_agent"), step("editor_agent")]} status="planning" />);
  expect(screen.getByText("Final touches")).toBeTruthy();
  expect(screen.queryByText("budget_agent")).toBeNull();
  expect(screen.queryByText("editor_agent")).toBeNull();
});

it("renders a friendly failure without inventing technical steps", () => {
  render(<ProgressSteps status="error" message="Planning failed. Please retry." />);
  expect(screen.getByText("We could not finish")).toBeTruthy();
  expect(screen.getAllByText("Planning failed. Please retry.").length).toBeGreaterThan(0);
  expect(screen.queryByText("intake")).toBeNull();
});

it("does not show progress before planning starts", () => {
  const { container } = render(<ProgressSteps />);
  expect(container.querySelectorAll("ol li")).toHaveLength(4);
  expect(screen.getByText("Your plan will appear here as each stage finishes.")).toBeTruthy();
});
