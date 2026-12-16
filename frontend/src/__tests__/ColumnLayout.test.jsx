import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ColumnLayout from "../components/ColumnLayout.jsx";

describe("ColumnLayout", () => {
  it("exposes an accessible separator and resizes with the keyboard", () => {
    const onResize = vi.fn();
    render(<ColumnLayout
      columns={[{ key: "plan", content: <p>Plan</p> }, { key: "map", content: <p>Map</p> }]}
      fractions={[0.6, 0.4]}
      minimumWidths={[440, 340]}
      availableWidth={1000}
      onResize={onResize}
    />);
    const separator = screen.getByRole("separator", { name: "Resize columns" });
    expect(separator.getAttribute("aria-orientation")).toBe("vertical");
    expect(separator.getAttribute("aria-valuemin")).toBe("44");
    expect(separator.getAttribute("aria-valuemax")).toBe("66");
    expect(separator.getAttribute("aria-valuenow")).toBe("60");
    fireEvent.keyDown(separator, { key: "ArrowRight" });
    expect(onResize).toHaveBeenCalledWith(0, 16, [0.6, 0.4]);
    fireEvent.keyDown(separator, { key: "End", shiftKey: true });
    expect(onResize).toHaveBeenLastCalledWith(0, 2000, [0.6, 0.4]);
  });
});
