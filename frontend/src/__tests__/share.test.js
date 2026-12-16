import { describe, expect, it } from "vitest";
import { calendarFileName, calendarIcs, calendarStartDate, escapeIcsText, itineraryText } from "../share.js";

const request = { destination: "Jaipur", start_date: "2027-02-28" };
const result = {
  draft: {
    city: "Jaipur",
    total_est_cost_inr: 4200,
    days: [
      {
        day: 1,
        date: "2027-02-28",
        stops: [
          { name: "Amer Fort", area: "Amer", time_slot: "morning", duration_minutes: 120, est_cost_inr: 1200, notes: "Arrive early." },
          { name: "City Palace", area: "Pink City", time_slot: "afternoon", duration_minutes: 90, est_cost_inr: 1000 },
          { name: "Sound & Light", area: "Fort", time_slot: "evening", duration_minutes: 60, est_cost_inr: 800 },
        ],
      },
      {
        day: 2,
        date: "2027-03-01",
        stops: [{ name: "Jal Mahal", area: "City", time_slot: "morning", duration_minutes: 45, est_cost_inr: 200 }],
      },
    ],
  },
};

describe("itineraryText", () => {
  it("writes a readable day-by-day itinerary", () => {
    const text = itineraryText(request, result);
    expect(text).toContain("Jaipur itinerary");
    expect(text).toContain("Costs are estimates.");
    expect(text).toContain("Day 1 — 28 Feb 2027");
    expect(text).toContain("1. Morning: Amer Fort");
    expect(text).toContain("Amer · 2h 0m · ₹1,200 est.");
    expect(text).toContain("Arrive early.");
    expect(text).toContain("Day 2 — 1 Mar 2027");
    expect(text).toContain("Total estimate: ₹4,200");
  });
  it("omits sample notes and destination-equal areas", () => {
    const quiet = {
      draft: {
        city: "Jaipur",
        total_est_cost_inr: 100,
        days: [{ day: 1, date: "2027-02-28", stops: [{ name: "Fort", area: "Jaipur", time_slot: "morning", duration_minutes: 60, est_cost_inr: 100, notes: "Offline sample based on the retrieved passage" }] }],
      },
    };
    const text = itineraryText(request, quiet);
    expect(text).not.toContain("Offline sample");
    expect(text).toContain("1h 0m · ₹100 est.");
  });
  it("does not export the evening free-time row", () => {
    const short = {
      draft: {
        city: "Jaipur",
        total_est_cost_inr: 100,
        days: [{ day: 1, date: "2027-02-28", stops: [{ name: "Fort", area: "Amer", time_slot: "morning", duration_minutes: 60, est_cost_inr: 100 }] }],
      },
    };
    expect(itineraryText(request, short)).not.toContain("free time");
    expect(calendarIcs(request, short, { stamp: new Date("2027-01-01T00:00:00Z") })).not.toContain("free time");
  });
  it("uses Free for zero-cost stops in text and calendar exports", () => {
    const free = { draft: { city: "Jaipur", total_est_cost_inr: 0, days: [{ day: 1, date: "2027-02-28", stops: [{ name: "Beach", area: "", time_slot: "morning", duration_minutes: 60, est_cost_inr: 0 }] }] } };
    const text = itineraryText(request, free);
    expect(text).toContain("Free");
    expect(text).not.toContain("₹0 est.");
    const ics = calendarIcs(request, free, { stamp: new Date("2027-01-01T00:00:00Z") });
    expect(ics).toContain("Free");
    expect(ics).not.toContain("Est. ₹0");
  });
});

describe("calendarIcs", () => {
  it("escapes text values", () => {
    expect(escapeIcsText('a,b;c\\d\ne')).toBe("a\\,b\\;c\\\\d\\ne");
  });

  it("creates one local event per stop at the time-slot hour", () => {
    const ics = calendarIcs(request, result, { stamp: new Date("2027-01-01T00:00:00Z") });
    expect(ics.startsWith("BEGIN:VCALENDAR\r\n")).toBe(true);
    expect(ics).toContain("VERSION:2.0");
    expect(ics).toContain("DTSTAMP:20270101T000000Z");
    expect(ics.match(/BEGIN:VEVENT/g)).toHaveLength(4);
    expect(ics).toContain("DTSTART:20270228T090000");
    expect(ics).toContain("DTSTART:20270228T130000");
    expect(ics).toContain("DTSTART:20270228T180000");
    expect(ics).toContain("DTSTART:20270301T090000");
    expect(ics).toContain("SUMMARY:Amer Fort");
    expect(ics).toContain("DESCRIPTION:Day 1: Amer Fort");
    expect(ics).toContain("DTEND:20270228T100000");
  });

  it("escapes commas, semicolons and line breaks in calendar text", () => {
    const tricky = {
      draft: {
        days: [{
          day: 1,
          date: "2027-02-28",
          stops: [{ name: "Fort, North; Gate", area: "Old\nTown", time_slot: "morning", est_cost_inr: 500 }],
        }],
      },
    };
    const ics = calendarIcs(request, tricky);
    expect(ics).toContain("SUMMARY:Fort\\, North\\; Gate");
    expect(ics).toContain("Old\\nTown");
  });

  it("returns an empty file without a start date or stops", () => {
    expect(calendarIcs({ destination: "Jaipur" }, { draft: { days: [{ day: 1, stops: [{ name: "Amer Fort" }] }] } })).toBe("");
    expect(calendarIcs(request, { draft: { days: [] } })).toBe("");
    expect(calendarStartDate({ destination: "Jaipur" }, { draft: { days: [{ date: "2027-02-28" }] } })).toBe("2027-02-28");
  });

  it("names the calendar file from the destination", () => {
    expect(calendarFileName(request, result)).toBe("jaipur-plan.ics");
  });
});
