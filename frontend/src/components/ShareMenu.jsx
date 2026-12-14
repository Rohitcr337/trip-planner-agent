import { useEffect, useRef, useState } from "react";
import { CalendarDays, ChevronDown, Copy, Printer, Share2 } from "lucide-react";
import {
  calendarFileName,
  calendarIcs,
  calendarStartDate,
  copyTextToClipboard,
  downloadTextFile,
  itineraryText,
} from "../share.js";

export default function ShareMenu({ request = {}, result = null }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState("");
  const containerRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);

  const days = result?.draft?.days || [];
  const hasStops = days.some((day) => (day.stops || []).length > 0);
  const canCalendar = Boolean(calendarStartDate(request, result) && hasStops);
  const items = [
    { id: "copy", label: "Copy as text", icon: Copy, disabled: false },
    { id: "print", label: "Print or save as PDF", icon: Printer, disabled: false },
    { id: "calendar", label: "Add to calendar", icon: CalendarDays, disabled: !canCalendar },
  ];

  useEffect(() => {
    if (!open) return undefined;
    const itemsInMenu = menuRef.current?.querySelectorAll('[role="menuitem"]:not([disabled])');
    itemsInMenu?.[0]?.focus();
    const onPointerDown = (event) => {
      if (!containerRef.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  const closeMenu = (focusButton = false) => {
    setOpen(false);
    if (focusButton) buttonRef.current?.focus();
  };

  const focusItem = (index) => {
    const itemsInMenu = [...(menuRef.current?.querySelectorAll('[role="menuitem"]:not([disabled])') || [])];
    if (!itemsInMenu.length) return;
    const bounded = (index + itemsInMenu.length) % itemsInMenu.length;
    itemsInMenu[bounded]?.focus();
  };

  const onButtonKeyDown = (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      closeMenu(true);
    }
  };

  const onMenuKeyDown = (event) => {
    const itemsInMenu = [...(menuRef.current?.querySelectorAll('[role="menuitem"]:not([disabled])') || [])];
    const index = itemsInMenu.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      focusItem(index + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      focusItem(index <= 0 ? itemsInMenu.length - 1 : index - 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      focusItem(0);
    } else if (event.key === "End") {
      event.preventDefault();
      focusItem(itemsInMenu.length - 1);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  };

  const choose = async (id) => {
    setOpen(false);
    if (id === "copy") {
      setStatus("Copying itinerary…");
      try {
        await copyTextToClipboard(itineraryText(request, result));
        setStatus("Itinerary copied.");
      } catch {
        setStatus("Copy failed. Select the text manually.");
      }
      return;
    }
    if (id === "print") {
      window.print();
      return;
    }
    if (id === "calendar") {
      const ics = calendarIcs(request, result);
      if (!ics) {
        setStatus("Add a start date before exporting to a calendar.");
        return;
      }
      downloadTextFile(calendarFileName(request, result), ics, "text/calendar");
      setStatus("Calendar file downloaded.");
    }
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? "share-plan-menu" : undefined}
        aria-label="Share plan"
        onClick={() => setOpen((current) => !current)}
        onKeyDown={onButtonKeyDown}
        className="inline-flex min-h-11 items-center gap-2 rounded-control border border-border-strong bg-surface px-4 text-small font-semibold text-text hover:bg-surface-muted"
      >
        <Share2 aria-hidden="true" className="size-4" />
        Share
        <ChevronDown aria-hidden="true" className={`size-4 transition-transform duration-(--duration-press) ease-standard motion-reduce:transition-none ${open ? "rotate-180" : ""}`} />
      </button>
      {open && (
        <div
          ref={menuRef}
          id="share-plan-menu"
          role="menu"
          aria-label="Share options"
          onKeyDown={onMenuKeyDown}
          className="absolute left-0 top-full z-20 mt-2 w-56 rounded-control border border-border bg-surface p-1 shadow-3"
        >
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                onClick={() => choose(item.id)}
                className="flex min-h-11 w-full items-center gap-3 rounded-tag px-3 text-left text-small font-semibold text-text hover:bg-primary-soft disabled:cursor-not-allowed disabled:text-text-muted"
              >
                <Icon aria-hidden="true" className="size-4" />
                {item.label}
              </button>
            );
          })}
        </div>
      )}
      {status && <p role="status" className="mt-2 text-small text-text-muted">{status}</p>}
    </div>
  );
}
