import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ColumnLayout from "../components/ColumnLayout.jsx";

const columns = [
  { key: "form", content: <p>Form</p> },
  { key: "plan", content: <p>Plan</p> },
  { key: "map", content: <p>Map</p> },
];

describe("ColumnLayout", () => {
  it("renders a labelled separator between each pair of columns", () => {
    render(<ColumnLayout
      columns={columns}
      fractions={[0.24, 0.44, 0.32]}
      minimumWidths={[280, 440, 320]}
      availableWidth={1048}
      onResize={vi.fn()}
    />);
    const first = screen.getByRole("separator", { name: "Resize form and plan columns" });
    const second = screen.getByRole("separator", { name: "Resize plan and map columns" });
    expect(first.getAttribute("aria-orientation")).toBe("vertical");
    expect(first.getAttribute("aria-valuemin")).toBe("27");
    expect(first.getAttribute("aria-valuemax")).toBe("58");
    expect(first.getAttribute("aria-valuenow")).toBe("24");
    expect(second.getAttribute("aria-valuenow")).toBe("44");
  });

  it("resizes with the keyboard and resets a divider on double-click", () => {
    const onResize = vi.fn();
    const onResetDivider = vi.fn();
    render(<ColumnLayout
      columns={columns}
      fractions={[0.24, 0.44, 0.32]}
      minimumWidths={[280, 440, 320]}
      availableWidth={1048}
      onResize={onResize}
      onResetDivider={onResetDivider}
    />);
    const separator = screen.getByRole("separator", { name: "Resize form and plan columns" });
    fireEvent.keyDown(separator, { key: "ArrowRight" });
    expect(onResize).toHaveBeenCalledWith(0, 16, [0.24, 0.44, 0.32]);
    fireEvent.keyDown(separator, { key: "ArrowLeft", shiftKey: true });
    expect(onResize).toHaveBeenLastCalledWith(0, -64, [0.24, 0.44, 0.32]);
    fireEvent.keyDown(separator, { key: "Home" });
    expect(onResize).toHaveBeenLastCalledWith(0, -2096, [0.24, 0.44, 0.32]);
    fireEvent.doubleClick(separator);
    expect(onResetDivider).toHaveBeenCalledWith(0);
  });
});
