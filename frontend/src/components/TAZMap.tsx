import { useEffect, useRef } from "react";
import L from "leaflet";
import type { MapPoint } from "../types";

interface TAZMapProps {
  geojson: GeoJSON.FeatureCollection | null;
  points: MapPoint[];
}

export function TAZMap({ geojson, points }: TAZMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerGroupRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = L.map(containerRef.current, {
      center: [22.9734, 78.6569], // India center
      zoom: 5,
      scrollWheelZoom: true,
    });

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 19,
    }).addTo(map);

    layerGroupRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
      layerGroupRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    const group = layerGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    const boundsList: L.LatLngBounds[] = [];

    if (geojson && geojson.features && geojson.features.length > 0) {
      const geoLayer = L.geoJSON(geojson, {
        style: {
          color: "#4f46e5",
          weight: 2,
          fillColor: "#6366f1",
          fillOpacity: 0.14,
        },
        onEachFeature: (feature, layer) => {
          const props = feature.properties || {};
          layer.bindPopup(
            `<div style="font-size:12px;">
              <strong>TAZ ${props.taz_id ?? ""}</strong><br/>
              ${props.taz_name ?? ""}<br/>
              ${props.area_sq_km ? `Area: ${props.area_sq_km} sq km` : ""}
            </div>`
          );
        },
      }).addTo(group);

      const b = geoLayer.getBounds();
      if (b.isValid()) boundsList.push(b);
    }

    points.forEach((pt) => {
      const isOrigin = pt.role === "origin";
      const color = pt.status === "mapped" ? (isOrigin ? "#059669" : "#2563eb") : pt.status === "ambiguous" ? "#d97706" : "#dc2626";
      const marker = L.circleMarker([pt.lat, pt.lon], {
        radius: 6,
        fillColor: color,
        color: "#ffffff",
        weight: 1.5,
        fillOpacity: 0.9,
      }).addTo(group);
      marker.bindPopup(
        `<div style="font-size:12px;">
          <strong>${pt.role.toUpperCase()}</strong>: ${pt.label}<br/>
          TAZ: ${pt.taz_id ? `${pt.taz_id} (${pt.taz_name})` : "Unassigned"}<br/>
          Method: ${pt.method}<br/>
          Confidence: ${(pt.confidence * 100).toFixed(1)}%
        </div>`
      );
    });

    if (boundsList.length > 0) {
      map.fitBounds(boundsList[0], { padding: [24, 24] });
    }
  }, [geojson, points]);

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5">
        <span className="text-sm font-semibold text-slate-800">Spatial Map View</span>
        <div className="flex items-center gap-3 text-[11px] text-slate-600">
          <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-emerald-600" />Origin (Mapped)</span>
          <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-blue-600" />Destination (Mapped)</span>
          <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-amber-600" />Ambiguous</span>
          <span className="flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-full bg-red-600" />Outside / Error</span>
        </div>
      </div>
      <div ref={containerRef} className="h-[360px] w-full" />
    </div>
  );
}
