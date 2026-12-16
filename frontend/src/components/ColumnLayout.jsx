import { useRef } from "react";

function percent(value) {
  return Math.round(Math.min(100, Math.max(0, value)) * 100);
}

const DIVIDER_LABELS = [
  "Resize form and plan columns",
  "Resize plan and map columns",
];

function Divider({ index, label, fractions, minimumWidths, availableWidth, onResize, onReset }) {
  const drag = useRef(null);
  const left = fractions[index] ?? 0;
  const minLeft = minimumWidths[index] ?? 0;
  const minRight = minimumWidths[index + 1] ?? 0;
  const valueMin = availableWidth > 0 ? percent(minLeft / availableWidth) : 0;
  const valueMax = availableWidth > 0 ? percent((availableWidth - minRight) / availableWidth) : 100;

  function onPointerDown(event) {
    if (event.button !== 0) return;
    event.preventDefault();
    drag.current = { startX: event.clientX, base: fractions.slice() };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function onPointerMove(event) {
    if (!drag.current) return;
    onResize(index, event.clientX - drag.current.startX, drag.current.base);
  }

  function onPointerUp(event) {
    drag.current = null;
    event.currentTarget.releasePointerCapture?.(event.pointerId);
  }

  function onKeyDown(event) {
    const step = event.shiftKey ? 64 : 16;
    let delta = 0;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") delta = step;
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") delta = -step;
    else if (event.key === "Home") delta = -availableWidth * 2;
    else if (event.key === "End") delta = availableWidth * 2;
    else return;
    event.preventDefault();
    onResize(index, delta, fractions.slice());
  }

  return (
    <button
      type="button"
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={valueMin}
      aria-valuemax={valueMax}
      aria-valuenow={percent(left)}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onReset?.(index)}
      className="planner-divider"
    >
      <span className="planner-divider-grip" aria-hidden="true">
        <span />
      </span>
    </button>
  );
}

export default function ColumnLayout({ columns = [], fractions = [], minimumWidths = [], availableWidth = 0, onResize, onResetDivider }) {
  return (
    <div className="planner-columns">
      {columns.map((column, index) => (
        <div key={column.key} className={`planner-column min-w-0 ${column.className || ""}`} style={{ "--column-fraction": fractions[index] ?? 1, "--column-min": `${minimumWidths[index] ?? 0}px` }}>
          {column.content}
          {index < columns.length - 1 && (
            <Divider
              index={index}
              label={DIVIDER_LABELS[index] || "Resize columns"}
              fractions={fractions}
              minimumWidths={minimumWidths}
              availableWidth={availableWidth}
              onResize={onResize}
              onReset={onResetDivider}
            />
          )}
        </div>
      ))}
    </div>
  );
}
