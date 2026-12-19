"""Self-hosted Pelias Geocoding API client with retries and India focus bias.

Never calls public Nominatim or paid third-party geocoding APIs.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from apps.geo_engine.ranker import GeoCandidate

logger = logging.getLogger(__name__)

# Map Pelias layer names -> internal entity types
PELIAS_LAYER_MAP: Dict[str, str] = {
    "street": "road",
    "address": "road",
    "venue": "landmark",
    "neighbourhood": "locality",
    "macrohood": "locality",
    "borough": "locality",
    "localadmin": "locality",
    "locality": "city",
    "county": "district",
    "macrocounty": "district",
    "region": "state",
    "macroregion": "state",
    "postalcode": "pincode",
}


class PeliasClient:
    """HTTP client for a self-hosted Pelias instance."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[int] = None,
        max_candidates: Optional[int] = None,
        country_code: Optional[str] = None,
        enabled: Optional[bool] = None,
    ):
        self.base_url = (base_url or getattr(settings, "PELIAS_BASE_URL", "http://pelias-api:4000")).rstrip("/")
        self.timeout = timeout if timeout is not None else getattr(settings, "PELIAS_TIMEOUT_SECONDS", 10)
        self.max_candidates = max_candidates if max_candidates is not None else getattr(settings, "PELIAS_MAX_CANDIDATES", 10)
        self.country_code = country_code or getattr(settings, "PELIAS_COUNTRY_CODE", "IND")
        self.enabled = enabled if enabled is not None else getattr(settings, "PELIAS_ENABLED", True)

        self.session = requests.Session()
        retry = Retry(
            total=2,
            backoff_factor=0.3,
            status_forcelist=(502, 503, 504),
            allowed_methods=("GET",),
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def health_check(self) -> Dict:
        if not self.enabled:
            return {"available": False, "base_url": self.base_url, "reason": "disabled"}
        try:
            resp = self.session.get(f"{self.base_url}/v1/search", params={"text": "India", "size": 1}, timeout=min(self.timeout, 3))
            return {"available": resp.status_code == 200, "base_url": self.base_url, "status_code": resp.status_code}
        except Exception as exc:
            return {"available": False, "base_url": self.base_url, "reason": str(exc)}

    def search(
        self,
        text: str,
        focus_point: Optional[Tuple[float, float]] = None,
        bounds: Optional[List[float]] = None,
        size: Optional[int] = None,
    ) -> List[GeoCandidate]:
        """Forward geocode query text against self-hosted Pelias with optional TAZ spatial bias."""
        if not self.enabled or not text or not text.strip():
            return []

        params: Dict[str, object] = {
            "text": text.strip(),
            "size": size or self.max_candidates,
            "boundary.country": self.country_code,
        }
        if focus_point:
            params["focus.point.lat"] = focus_point[0]
            params["focus.point.lon"] = focus_point[1]
        if bounds and len(bounds) == 4:
            min_lon, min_lat, max_lon, max_lat = bounds
            # Slightly expand search rectangle around TAZ extent so border roads/stations are returned
            pad_lon = max((max_lon - min_lon) * 0.25, 0.05)
            pad_lat = max((max_lat - min_lat) * 0.25, 0.05)
            params["boundary.rect.min_lon"] = min_lon - pad_lon
            params["boundary.rect.min_lat"] = min_lat - pad_lat
            params["boundary.rect.max_lon"] = max_lon + pad_lon
            params["boundary.rect.max_lat"] = max_lat + pad_lat

        try:
            resp = self.session.get(f"{self.base_url}/v1/search", params=params, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.debug("Pelias search failed for '%s': %s", text, exc)
            return []

        return self._parse_features(payload.get("features", []))

    def reverse(self, lat: float, lon: float, size: int = 5) -> List[GeoCandidate]:
        """Reverse geocode WGS84 coordinates against self-hosted Pelias."""
        if not self.enabled:
            return []
        try:
            resp = self.session.get(
                f"{self.base_url}/v1/reverse",
                params={"point.lat": lat, "point.lon": lon, "size": size, "boundary.country": self.country_code},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.debug("Pelias reverse geocode failed for (%s, %s): %s", lat, lon, exc)
            return []
        return self._parse_features(payload.get("features", []))

    def _parse_features(self, features: List[Dict]) -> List[GeoCandidate]:
        candidates: List[GeoCandidate] = []
        for feat in features:
            geom = feat.get("geometry") or {}
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            props = feat.get("properties") or {}
            layer = str(props.get("layer") or "").lower()
            name = str(props.get("name") or props.get("label") or "").strip()
            if not name:
                continue

            entity_type = PELIAS_LAYER_MAP.get(layer, "unknown")
            lower_name = name.lower()
            if "railway station" in lower_name or lower_name.endswith(" station"):
                entity_type = "railway_station"
            elif "mall" in lower_name:
                entity_type = "mall"
            elif "hospital" in lower_name:
                entity_type = "hospital"

            source_name = str(props.get("source") or "pelias")
            source_id = str(props.get("source_id") or props.get("gid") or "")
            license_str = "ODbL (OpenStreetMap)" if "openstreet" in source_name else ("CC BY 4.0 (GeoNames)" if "geoname" in source_name else source_name)

            candidates.append(
                GeoCandidate(
                    name=name,
                    latitude=lat,
                    longitude=lon,
                    source="pelias" if source_name not in ("osm", "geonames") else source_name,
                    source_identifier=source_id,
                    entity_type=entity_type,
                    city=str(props.get("locality") or props.get("localadmin") or ""),
                    district=str(props.get("county") or ""),
                    state=str(props.get("region") or ""),
                    pincode=str(props.get("postalcode") or ""),
                    geocoder_confidence=float(props.get("confidence") or 0.0),
                    license=license_str,
                    metadata={"pelias_layer": layer, "pelias_label": props.get("label", ""), "pelias_source": source_name},
                )
            )
        return candidates
