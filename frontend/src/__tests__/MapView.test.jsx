import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import MapView from "../components/MapView.jsx";

const map = vi.hoisted(() => ({ fitBounds: vi.fn(), setView: vi.fn(), attributionControl: { setPrefix: vi.fn() } }));
vi.mock("react-leaflet", () => ({
  MapContainer: ({ children, center }) => <div data-testid="map" data-center={JSON.stringify(center)}>{children}</div>,
  TileLayer: ({ attribution, url, eventHandlers }) => <button data-url={url} data-attribution={attribution} onClick={eventHandlers.tileerror}>Simulate tile error</button>,
  Marker: ({ title, position, icon }) => {
    // Leaflet creates marker titles once instead of updating them.
    const [initialTitle] = useState(title);
    return <button title={initialTitle} data-position={JSON.stringify(position)} data-pin={icon.options.html}>{initialTitle}</button>;
  },
  Popup: () => null,
  Polyline: ({ positions }) => <span data-testid="route" data-positions={JSON.stringify(positions)} />,
  useMap: () => map,
}));

const center = { lat: 26.9124, lon: 75.7873 };
const fort = { name: "Amber Fort", area: "Amer", lat: 26.9, lon: 75.8 };
const palace = { name: "City Palace", area: "Old City", lat: 26.925, lon: 75.823 };
const market = { name: "Hawa Mahal", area: "", lat: null, lon: null };
const local = { name: "Local Market", area: "Goa", lat: null, lon: null };
const draft = { city: "Goa", days: [{ day: 1, stops: [market, fort, local] }, { day: 2, stops: [palace] }] };
beforeEach(() => vi.clearAllMocks());

describe("MapView", () => {
  it("uses the selected day, hides empty or destination-equal areas, and shows no unavailable note", () => {
    render(<MapView draft={{ city: "Goa", days: [{ day: 1, stops: [market, fort, local] }] }} cityCenter={center} selectedDay={1} />);
    expect(screen.getByRole("region", { name: "Map for day 1" })).toBeTruthy();
    const list = screen.getByRole("list", { name: "Places for day 1" });
    expect(list.textContent).toContain("Hawa Mahal");
    expect(list.textContent).toContain("Local Market");
    expect(list.textContent).toContain("Amber Fort");
    expect(within(list).queryByText("Location unavailable")).toBeNull();
    expect(screen.queryByText("Goa")).toBeNull();
    expect(screen.queryByText(/Map pins appear/)).toBeNull();
    expect(screen.queryByRole("button", { name: "All days" })).toBeNull();
    expect(map.setView).toHaveBeenCalledWith([fort.lat, fort.lon], 12);
    expect(map.fitBounds).not.toHaveBeenCalled();
  });

  it("lets the timeline choose the day and toggles all days without day chips", () => {
    const { rerender } = render(<MapView draft={draft} cityCenter={center} selectedDay={1} />);
    expect(screen.getByRole("region", { name: "Map for day 1" })).toBeTruthy();
    expect(screen.getByTitle("Day 1, stop 2: Amber Fort").getAttribute("data-pin")).toContain(">2</span>");
    expect(screen.queryByTitle("Day 1, stop 1: Hawa Mahal")).toBeNull();
    expect(screen.queryByRole("button", { name: "Day 1" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Day 2" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "All days" }));
    expect(screen.getByRole("region", { name: "Map for all days" })).toBeTruthy();
    expect(screen.getByTitle("Day 2, stop 1: City Palace")).toBeTruthy();
    expect(screen.getByRole("button", { name: "All days" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("list", { name: "Places for day 1" })).toBeTruthy();

    rerender(<MapView draft={draft} cityCenter={center} selectedDay={2} />);
    expect(screen.getByRole("region", { name: "Map for day 2" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "All days" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("connects only adjacent located stops and shows every day's routes in all-days mode", () => {
    const north = { name: "North Fort", area: "North", lat: 26.95, lon: 75.8 };
    const south = { name: "South Fort", area: "South", lat: 26.85, lon: 75.8 };
    const east = { name: "East Fort", area: "East", lat: 26.9, lon: 75.9 };
    const west = { name: "West Fort", area: "West", lat: 26.9, lon: 75.7 };
    const routed = { city: "Goa", days: [{ day: 1, stops: [fort, south, market] }, { day: 2, stops: [market, east, west] }] };
    render(<MapView draft={routed} cityCenter={center} selectedDay={1} />);
    expect(screen.getAllByTestId("route")).toHaveLength(1);
    expect(screen.getByText("Lines show stop order, not road routes.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "All days" }));
    expect(screen.getAllByTestId("route")).toHaveLength(2);
    expect(screen.getByTitle("Day 2, stop 2: East Fort")).toBeTruthy();
  });

  it.each([
    { lat: null, lon: 75 }, { lat: 26, lon: undefined },
    { lat: "26", lon: 75 }, { lat: 91, lon: 75 }, { lat: 26, lon: 181 },
  ])("still shows the map card centred on the city when stops have invalid or missing coordinates %j", (point) => {
    render(<MapView draft={{ city: "Goa", days: [{ day: 1, stops: [{ name: "Market", ...point }] }] }} cityCenter={center} selectedDay={1} />);
    expect(screen.getByRole("heading", { name: "Your route" })).toBeTruthy();
    expect(screen.queryByTitle(/stop 1:/)).toBeNull();
    expect(screen.getByRole("list", { name: "Places for day 1" }).textContent).toContain("Market");
    expect(screen.queryByTestId("route")).toBeNull();
    expect(map.fitBounds).not.toHaveBeenCalled();
    expect(map.setView).toHaveBeenCalledWith([center.lat, center.lon], 12);
  });

  it("uses the direct OpenStreetMap tile URL, shows attribution, and retries by remounting the tile layer", () => {
    const { rerender } = render(<MapView draft={draft} cityCenter={center} selectedDay={1} />);
    const firstLayer = screen.getByText("Simulate tile error");
    expect(firstLayer.getAttribute("data-url")).toBe("https://tile.openstreetmap.org/{z}/{x}/{y}.png");
    expect(firstLayer.getAttribute("data-attribution")).toContain("OpenStreetMap");
    fireEvent.click(firstLayer);
    expect(screen.getByText(/Map tiles could not load/)).toBeTruthy();
    expect(screen.getByRole("list", { name: "Places for day 1" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.queryByText(/Map tiles could not load/)).toBeNull();
    expect(screen.getByText("Simulate tile error")).not.toBe(firstLayer);

    rerender(<MapView draft={null} cityCenter={center} selectedDay={null} />);
    expect(screen.getByRole("heading", { name: "Your route" })).toBeTruthy();
    expect(screen.getByText("No stops were included for this day.")).toBeTruthy();
  });
});
