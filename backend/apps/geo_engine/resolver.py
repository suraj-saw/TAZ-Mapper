"""End-to-end Location Resolution Engine combining:
1. Persistent GeocodingCache lookup (zero redundant geocoding calls)
2. Text normalization & Indian NLP entity extraction
3. Pelias self-hosted geocoding search (biased to TAZ extent)
4. Local Gazetteer search (OSM / GeoNames / India PIN entities & aliases)
5. Hybrid multi-factor candidate ranking with spatial compatibility check
6. Persistent caching of resolution results & candidate breakdowns
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from django.conf import settings
from django.db.models import F, Q

from apps.gazetteer.models import GeocodingCache, LocationAlias, LocationEntity
from apps.gazetteer.pelias_client import PeliasClient
from apps.taz.models import TAZBoundary, TAZDataset

from .nlp_extractor import ExtractedLocation, LocationNLPExtractor
from .normalizer import build_context_hash, normalize_for_matching, normalize_text
from .ranker import GeoCandidate, HybridCandidateRanker
from .spatial_assigner import SpatialTAZAssigner

logger = logging.getLogger(__name__)


class LocationResolver:
    """Resolves unique location strings to ranked real-world geographical entities."""

    def __init__(
        self,
        dataset: Optional[TAZDataset] = None,
        context_state: Optional[str] = None,
        context_city: Optional[str] = None,
        spatial_assigner: Optional[SpatialTAZAssigner] = None,
        pelias_client: Optional[PeliasClient] = None,
        nlp_extractor: Optional[LocationNLPExtractor] = None,
        ranker: Optional[HybridCandidateRanker] = None,
        use_cache: bool = True,
    ):
        self.dataset = dataset
        self.context_state = (context_state or (dataset.default_state if dataset else "") or "").strip()
        self.context_city = (context_city or (dataset.default_city if dataset else "") or "").strip()
        self.bounds: Optional[List[float]] = dataset.bounds if (dataset and dataset.bounds) else None
        self.centroid: Optional[Tuple[float, float]] = (
            (dataset.centroid_lat, dataset.centroid_lon)
            if (dataset and dataset.centroid_lat is not None and dataset.centroid_lon is not None)
            else None
        )
        self.context_hash = build_context_hash(
            dataset_id=str(dataset.id) if dataset else None,
            state=self.context_state,
            city=self.context_city,
            bounds=self.bounds,
        )
        self.spatial_assigner = spatial_assigner
        self.pelias = pelias_client or PeliasClient()
        self.nlp = nlp_extractor or LocationNLPExtractor(
            spacy_model=getattr(settings, "SPACY_MODEL", "en_core_web_sm"),
            enable_libpostal=getattr(settings, "ENABLE_LIBPOSTAL", False),
        )
        self.ranker = ranker or HybridCandidateRanker(
            ambiguity_margin=getattr(settings, "DEFAULT_AMBIGUITY_MARGIN", 0.07)
        )
        self.use_cache = use_cache

    def resolve_one(self, raw_text: str) -> Tuple[Dict, bool]:
        """Resolve a single location string.

        Returns (resolution_payload, was_cache_hit).
        """
        norm_query = normalize_text(raw_text)
        if not norm_query:
            return {
                "normalized_query": "",
                "extracted_entities": {},
                "selected_candidate": None,
                "candidate_results": [],
                "resolution_status": "unmatched",
                "confidence": 0.0,
                "source": "",
            }, False

        # 1. Persistent cache lookup
        if self.use_cache:
            cached = GeocodingCache.objects.filter(
                normalized_query=norm_query,
                context_hash=self.context_hash,
            ).first()
            if cached:
                GeocodingCache.objects.filter(pk=cached.pk).update(hit_count=F("hit_count") + 1)
                return {
                    "normalized_query": cached.normalized_query,
                    "extracted_entities": cached.extracted_entities,
                    "selected_candidate": cached.selected_candidate,
                    "candidate_results": cached.candidate_results,
                    "resolution_status": cached.resolution_status,
                    "confidence": cached.confidence,
                    "source": cached.source,
                }, True

        # 2. NLP Entity Extraction
        extracted = self.nlp.extract(
            raw_text,
            context_city=self.context_city or None,
            context_state=self.context_state or None,
        )

        # 3. Candidate retrieval from multiple sources
        candidates: List[GeoCandidate] = []
        candidates.extend(self._search_pelias(extracted))
        candidates.extend(self._search_local_gazetteer(extracted))

        # Deduplicate near-identical candidates returned by both Pelias and local gazetteer
        candidates = self._deduplicate_candidates(candidates)

        # Secondary compatibility fallback: only add TAZ polygon centroids if no real-world candidate scored well
        spatial_check = (
            (lambda c: self.spatial_assigner.is_compatible(c.latitude, c.longitude))
            if self.spatial_assigner
            else None
        )

        ranked, status, confidence = self.ranker.rank(
            extracted=extracted,
            candidates=candidates,
            dataset_centroid=self.centroid,
            dataset_bounds=self.bounds,
            spatial_check_fn=spatial_check,
        )

        # If primary gazetteer/Pelias sources produced no viable match, try secondary TAZ boundary match
        if status == "unmatched" and self.dataset is not None:
            taz_candidates = self._search_taz_boundaries(extracted)
            if taz_candidates:
                ranked_taz, status_taz, conf_taz = self.ranker.rank(
                    extracted=extracted,
                    candidates=taz_candidates,
                    dataset_centroid=self.centroid,
                    dataset_bounds=self.bounds,
                    spatial_check_fn=spatial_check,
                )
                if status_taz in ("resolved", "ambiguous"):
                    ranked = ranked_taz
                    status = status_taz
                    confidence = round(conf_taz * 0.85, 4)  # Penalize secondary fallback confidence

        selected = ranked[0].to_dict() if (ranked and status in ("resolved", "ambiguous")) else None
        source = selected.get("source", "") if selected else ""
        candidate_dicts = [c.to_dict() for c in ranked[:8]]

        # 4. Save to persistent GeocodingCache
        if self.use_cache:
            GeocodingCache.objects.update_or_create(
                normalized_query=norm_query,
                context_hash=self.context_hash,
                defaults={
                    "raw_example": str(raw_text)[:512],
                    "extracted_entities": extracted.to_dict(),
                    "candidate_results": candidate_dicts,
                    "selected_candidate": selected,
                    "resolution_status": status,
                    "confidence": confidence,
                    "source": source,
                    "hit_count": 1,
                },
            )

        return {
            "normalized_query": norm_query,
            "extracted_entities": extracted.to_dict(),
            "selected_candidate": selected,
            "candidate_results": candidate_dicts,
            "resolution_status": status,
            "confidence": confidence,
            "source": source,
        }, False

    def _search_pelias(self, extracted: ExtractedLocation) -> List[GeoCandidate]:
        query = extracted.cleaned_query or extracted.place_name or extracted.normalized_text
        if not query:
            return []
        results = self.pelias.search(query, focus_point=self.centroid, bounds=self.bounds)
        # If contextualized query returned nothing, retry with core place_name alone biased to TAZ centroid
        if not results and extracted.place_name and extracted.place_name.lower() != query.lower():
            results = self.pelias.search(extracted.place_name, focus_point=self.centroid, bounds=self.bounds)
        return results

    def _search_local_gazetteer(self, extracted: ExtractedLocation) -> List[GeoCandidate]:
        place_norm = normalize_for_matching(extracted.place_name or extracted.normalized_text)
        if not place_norm:
            return []

        tokens = [t for t in place_norm.split() if len(t) >= 3]
        entity_q = Q(normalized_name=place_norm) | Q(normalized_name__icontains=place_norm)
        for tok in tokens[:3]:
            entity_q |= Q(normalized_name__icontains=tok)

        if extracted.pincode:
            entity_q |= Q(pincode=extracted.pincode)

        qs = LocationEntity.objects.filter(entity_q)
        if extracted.city:
            city_norm = normalize_for_matching(extracted.city)
            city_qs = qs.filter(Q(city__iexact=extracted.city) | Q(city__icontains=city_norm))
            if city_qs.exists():
                qs = city_qs
        elif extracted.state:
            state_qs = qs.filter(state__iexact=extracted.state)
            if state_qs.exists():
                qs = state_qs

        entities = list(qs.prefetch_related("aliases")[:25])

        # Also check LocationAlias matches
        alias_q = Q(normalized_alias=place_norm) | Q(normalized_alias__icontains=place_norm)
        alias_matches = LocationAlias.objects.filter(alias_q).select_related("location_entity")[:20]
        seen_ids = {e.id for e in entities}
        for am in alias_matches:
            if am.location_entity_id not in seen_ids:
                entities.append(am.location_entity)
                seen_ids.add(am.location_entity_id)

        candidates: List[GeoCandidate] = []
        for ent in entities:
            aliases = [a.alias for a in ent.aliases.all()] if hasattr(ent, "_prefetched_objects_cache") and "aliases" in ent._prefetched_objects_cache else []
            candidates.append(
                GeoCandidate(
                    name=ent.display_name,
                    latitude=ent.latitude,
                    longitude=ent.longitude,
                    source=ent.source,
                    source_identifier=ent.source_identifier,
                    entity_type=ent.entity_type,
                    city=ent.city,
                    district=ent.district,
                    state=ent.state,
                    pincode=ent.pincode,
                    aliases=aliases,
                    geometry_wkt=ent.geometry_wkt,
                    geocoder_confidence=ent.importance,
                    license=ent.license,
                )
            )
        return candidates

    def _search_taz_boundaries(self, extracted: ExtractedLocation) -> List[GeoCandidate]:
        """Last-resort secondary candidates from the uploaded TAZ dataset (never hardcoded)."""
        if self.dataset is None:
            return []
        place_norm = normalize_for_matching(extracted.place_name or extracted.normalized_text)
        if not place_norm:
            return []
        tokens = [t for t in place_norm.split() if len(t) >= 3]
        q = Q(taz_name__icontains=place_norm)
        for tok in tokens[:2]:
            q |= Q(taz_name__icontains=tok)

        boundaries = TAZBoundary.objects.filter(dataset=self.dataset).filter(q)[:15]
        candidates: List[GeoCandidate] = []
        for b in boundaries:
            if b.centroid_lat is None or b.centroid_lon is None:
                continue
            candidates.append(
                GeoCandidate(
                    name=b.taz_name,
                    latitude=b.centroid_lat,
                    longitude=b.centroid_lon,
                    source="taz_secondary",
                    source_identifier=f"{self.dataset.id}:{b.taz_id}",
                    entity_type="locality",
                    city=self.context_city,
                    state=self.context_state,
                    geocoder_confidence=0.6,
                    license="User-uploaded TAZ GeoJSON",
                    metadata={"taz_id": b.taz_id, "secondary_fallback": True},
                )
            )
        return candidates

    @staticmethod
    def _deduplicate_candidates(candidates: List[GeoCandidate]) -> List[GeoCandidate]:
        seen = set()
        unique: List[GeoCandidate] = []
        for c in candidates:
            key = (normalize_for_matching(c.name), round(c.latitude, 4), round(c.longitude, 4))
            if key in seen:
                continue
            seen.add(key)
            unique.append(c)
        return unique
