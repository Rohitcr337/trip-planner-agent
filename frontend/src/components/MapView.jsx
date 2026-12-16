import { useEffect, useState } from "react";
import { divIcon } from "leaflet";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import { Info, MapPin } from "lucide-react";
import { visibleArea } from "../format.js";

function hasCoordinates(stop) {
  return Number.isFinite(stop?.lat) && Number.isFinite(stop?.lon) && Math.abs(stop.lat) <= 90 && Math.abs(stop.lon) <= 180;
}

function MapViewport({ points, center }) {
  const map = useMap();

  useEffect(() => {
    if (points.length > 1) {
      map.fitBounds(points, { padding: [32, 32], maxZoom: 14 });
    } else {
      map.setView(center, 12);
    }
  }, [center, map, points]);

  return null;
}

export default function MapView({ draft, cityCenter, selectedDay }) {
  const days = draft?.days ?? [];
  const [showAll, setShowAll] = useState(false);
  const [tileError, setTileError] = useState(false);
  const [tileAttempt, setTileAttempt] = useState(0);

  useEffect(() => {
    setShowAll(false);
  }, [selectedDay]);

  const activeDay = days.find((item) => item.day === selectedDay) ?? days[0];
  const visibleDays = showAll ? days : activeDay ? [activeDay] : [];
  const visibleStops = visibleDays.flatMap((day) => (day.stops ?? []).map((stop, index) => ({ ...stop, day: day.day, index })));
  const points = visibleStops.filter(hasCoordinates).map((stop) => [stop.lat, stop.lon]);
  const routes = visibleDays.flatMap((day) => {
    const stops = day.stops ?? [];
    return stops.slice(1).flatMap((stop, offset) => {
      const previous = stops[offset];
      return hasCoordinates(previous) && hasCoordinates(stop)
        ? [{ key: `${day.day}-${offset + 1}`, positions: [[previous.lat, previous.lon], [stop.lat, stop.lon]] }]
        : [];
    });
  });
  const located = days.flatMap((day) => (day.stops ?? []).filter(hasCoordinates));
  const fallbackCenter = cityCenter || located[0] || { lat: 20, lon: 0 };
  const center = points.length
    ? [points.reduce((sum, point) => sum + point[0], 0) / points.length, points.reduce((sum, point) => sum + point[1], 0) / points.length]
    : [fallbackCenter.lat, fallbackCenter.lon];
  const hasAnyCoordinates = days.some((day) => (day.stops ?? []).some(hasCoordinates));
  const showAllToggle = days.length > 1 && hasAnyCoordinates;
  const regionLabel = showAll ? "Map for all days" : activeDay ? `Map for day ${activeDay.day}` : "Destination map";
  const listDay = activeDay;
  const listStops = listDay?.stops ?? [];

  return (
    <section aria-labelledby="map-heading" className="self-start rounded-card bg-surface p-4 shadow-1 sm:p-6 lg:sticky lg:top-6">
      <div className="flex items-start gap-3">
        <span className="rounded-control bg-primary-soft p-2 text-primary"><MapPin aria-hidden="true" className="size-5" /></span>
        <div>
          <h2 id="map-heading" className="text-h3">Your route</h2>
          <p className="mt-1 text-small text-text-muted">See where each day takes you.</p>
        </div>
      </div>

      {showAllToggle && (
        <button
          type="button"
          aria-pressed={showAll}
          onClick={() => setShowAll((current) => !current)}
          className={`mt-4 inline-flex min-h-11 items-center rounded-control border px-3 text-caption font-semibold transition-colors duration-(--duration-press) ease-standard ${showAll ? "border-primary bg-primary-soft text-primary" : "border-border-strong bg-surface text-text hover:bg-surface-muted"}`}
        >
          All days
        </button>
      )}

      <div role="region" aria-label={regionLabel} className="relative mt-4 h-[340px] overflow-hidden rounded-card sm:h-[400px]">
        <MapContainer center={center} zoom={12} scrollWheelZoom className="h-full w-full">
          <TileLayer
            key={tileAttempt}
            attribution="&copy; <a href=&quot;https://www.openstreetmap.org/copyright&quot;>OpenStreetMap</a> contributors"
            url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
            eventHandlers={{ tileerror: () => setTileError(true) }}
          />
          <MapViewport points={points} center={center} />
          {visibleStops.map((stop) => {
            if (!hasCoordinates(stop)) return null;
            const area = visibleArea(stop.area, draft?.city);
            return (
              <Marker
                key={`${stop.day}-${stop.index}`}
                position={[stop.lat, stop.lon]}
                icon={divIcon({ className: "cairn-numbered-marker", html: `<span class="cairn-map-pin">${stop.index + 1}</span>`, iconSize: [44, 44], iconAnchor: [22, 22] })}
                title={`Day ${stop.day}, stop ${stop.index + 1}: ${stop.name}`}
                alt={`Day ${stop.day}, stop ${stop.index + 1}: ${stop.name}`}
              >
                <Popup>
                  <p className="font-semibold">{stop.index + 1}. {stop.name}</p>
                  {area && <p className="text-text-muted">{area}</p>}
                </Popup>
              </Marker>
            );
          })}
          {routes.map((route) => (
            <Polyline key={route.key} positions={route.positions} pathOptions={{ color: "var(--color-primary)", weight: 3, opacity: 0.75 }} />
          ))}
        </MapContainer>
        {tileError && (
          <div role="status" className="absolute inset-x-3 bottom-3 z-[500] flex flex-wrap items-center justify-center gap-2 rounded-control bg-surface/95 p-3 text-center text-small text-warning shadow-1">
            <span><Info aria-hidden="true" className="mr-1.5 inline size-4" />Map tiles could not load. Check your connection and try again.</span>
            <button
              type="button"
              onClick={() => {
                setTileError(false);
                setTileAttempt((attempt) => attempt + 1);
              }}
              className="inline-flex min-h-11 items-center rounded-control border border-border-strong bg-surface px-3 text-caption font-semibold text-text hover:bg-surface-muted"
            >
              Try again
            </button>
          </div>
        )}
        {routes.length > 0 && <p className="pointer-events-none absolute bottom-3 left-3 z-[500] rounded-control bg-surface/90 px-3 py-2 text-caption text-text-muted shadow-1">Lines show stop order, not road routes.</p>}
      </div>

      <div className="mt-5">
        <h3 className="text-h3">{listDay ? `Day ${listDay.day} place list` : "Place list"}</h3>
        {listStops.length ? (
          <ol aria-label={listDay ? `Places for day ${listDay.day}` : "Places"} className="mt-3 space-y-3">
            {listStops.map((stop, index) => {
              const area = visibleArea(stop.area, draft?.city);
              return (
                <li key={`${listDay?.day ?? "day"}-${index}`} className="flex gap-3">
                  <span className="flex size-7 shrink-0 items-center justify-center rounded-pill bg-primary-soft text-caption font-semibold text-primary">{index + 1}</span>
                  <div className="min-w-0">
                    <p className="break-words font-semibold">{stop.name}</p>
                    {area && <p className="break-words text-text-muted">{area}</p>}
                  </div>
                </li>
              );
            })}
          </ol>
        ) : (
          <p className="mt-3 text-small text-text-muted">No stops were included for this day.</p>
        )}
      </div>
    </section>
  );
}
