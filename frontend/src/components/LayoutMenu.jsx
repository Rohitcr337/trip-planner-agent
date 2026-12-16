import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, RotateCcw, SlidersHorizontal } from "lucide-react";
import { DEFAULT_FRACTIONS, LAYOUT_PRESETS, LAYOUT_PRESET_NAMES } from "../layout.js";

function matchesPreset(fractions, preset) {
  return preset.every((value, index) => Math.abs((fractions[index] ?? 0) - value) < 0.005);
}

export default function LayoutMenu({ fractions, onSelect, onReset }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onPointerDown = (event) => {
      if (!rootRef.current?.contains(event.target)) setOpen(false);
    };
    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    menuRef.current?.querySelector("[role='menuitem']")?.focus();
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const itemClass = "flex min-h-11 w-full items-center gap-2 rounded-control px-3 text-left text-small font-semibold text-text hover:bg-surface-muted focus-visible:bg-surface-muted focus-visible:outline-none";

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
        className="inline-flex min-h-11 items-center gap-2 rounded-control border border-border-strong bg-surface px-3 text-small font-semibold text-text hover:bg-surface-muted"
      >
        <SlidersHorizontal aria-hidden="true" className="size-4" />
        Layout
        <ChevronDown aria-hidden="true" className="size-4" />
      </button>
      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label="Layout presets"
          className="absolute right-0 z-30 mt-1 w-56 rounded-card border border-border bg-surface p-1 shadow-2"
        >
          {Object.entries(LAYOUT_PRESET_NAMES).map(([key, name]) => {
            const active = matchesPreset(fractions, LAYOUT_PRESETS[key] || DEFAULT_FRACTIONS);
            return (
              <button
                key={key}
                type="button"
                role="menuitem"
                aria-current={active ? "true" : undefined}
                onClick={() => {
                  onSelect(LAYOUT_PRESETS[key]);
                  setOpen(false);
                  buttonRef.current?.focus();
                }}
                className={itemClass}
              >
                <Check aria-hidden="true" className={`size-4 ${active ? "text-primary" : "text-transparent"}`} />
                {name}
              </button>
            );
          })}
          <div className="my-1 border-t border-border" role="separator" />
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              onReset();
              setOpen(false);
              buttonRef.current?.focus();
            }}
            className={itemClass}
          >
            <RotateCcw aria-hidden="true" className="size-4 text-text-muted" />
            Reset layout
          </button>
        </div>
      )}
    </div>
  );
}
