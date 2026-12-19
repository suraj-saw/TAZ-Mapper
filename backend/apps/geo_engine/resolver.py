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
import re
from typing import Dict, List, Optional, Tuple

from django.conf import settings
from django.db.models import F, Q

from apps.gazetteer.models import GeocodingCache, LocationAlias, LocationEntity
from apps.gazetteer.pelias_client import PeliasClient
from apps.taz.models import TAZBoundary, TAZDataset

from .nlp_extractor import ExtractedLocation, LocationNLPExtractor
from .normalizer import build_context_hash, normalize_for_matching, normalize_text, phonetic_key_india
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

        # Secondary/verification check against the uploaded TAZ dataset's own named boundaries.
        # Handles: (a) missing gazetteer entries, (b) faraway false positives (e.g. Surat Airport in Kerala),
        # (c) road candidates hijacking locality queries (e.g. "Udhna" -> "Udhna Road"),
        # (d) multi-TAZ localities spanning several polygons (e.g. Dindoli, Rundh, Vesu, Dumas).
        if self.dataset is not None:
            taz_match = self._find_matching_taz_group(extracted)
            if taz_match is not None:
                taz_cand, match_quality = taz_match
                should_use_taz = False
                top_cand = ranked[0] if ranked else None

                if status == "unmatched" or top_cand is None:
                    should_use_taz = True
                elif match_quality >= 0.88:
                    if not top_cand.spatially_compatible:
                        # Real-world candidate is outside TAZ extent while an exact/phonetic TAZ zone exists
                        should_use_taz = True
                    elif extracted.entity_type == "locality" and top_cand.entity_type in ("road", "street", "highway"):
                        # Road matched a locality query
                        should_use_taz = True
                    elif len(taz_cand.metadata.get("matched_taz_ids") or []) > 1:
                        # Broad locality explicitly maps to multiple TAZ polygons in the dataset
                        should_use_taz = True
                    elif self.spatial_assigner is not None:
                        # Verify whether the geocoded point actually landed inside one of the matching TAZs
                        probe = self.spatial_assigner.assign(
                            lat=top_cand.latitude,
                            lon=top_cand.longitude,
                            max_nearest_distance_m=0.0,
                        )
                        matched_ids = set(taz_cand.metadata.get("matched_taz_ids") or [])
                        if probe.taz_id not in matched_ids:
                            should_use_taz = True

                if should_use_taz:
                    taz_cand.spatially_compatible = True
                    taz_cand.score = round(min(0.95, 0.72 + 0.22 * match_quality), 4)
                    taz_cand.score_breakdown = {
                        "name_similarity": round(match_quality, 4),
                        "context_consistency": 1.0,
                        "entity_type": 1.0,
                        "geo_relevance": 1.0,
                        "spatial_compatibility": 1.0,
                        "source_reliability": 0.90,
                    }
                    ranked = [taz_cand] + [c for c in ranked if c is not taz_cand]
                    is_multi = len(taz_cand.metadata.get("matched_taz_ids") or []) > 1
                    status = "ambiguous" if is_multi else "resolved"
                    confidence = taz_cand.score
            else:
                # Fallback for qualified intra-city addresses whose specific sub-place is missing,
                # resolved outside the TAZ dataset, or only had a weak fuzzy match inside the wrong zone:
                # e.g. "Ashapuri Society (Udhna)", "Satyanagar Society, Udhna", "HARINAGAR, UDHNA",
                #      "CHIKUVADI, KATARGAM", "Udhna Darwaja", "Ring Road (Adajan)"
                top_cand = ranked[0] if ranked else None
                weak_match = (
                    top_cand is None
                    or status == "unmatched"
                    or not top_cand.spatially_compatible
                    or top_cand.score_breakdown.get("name_similarity", 0.0) < 0.85
                )
                if not weak_match and top_cand is not None and self.spatial_assigner is not None:
                    probe = self.spatial_assigner.assign(
                        lat=top_cand.latitude,
                        lon=top_cand.longitude,
                        max_nearest_distance_m=0.0,
                    )
                    if probe.taz_id is None:
                        weak_match = True

                if weak_match:
                    fallback_match = None
                    fallback_label = ""
                    if extracted.locality:
                        fallback_match = self._find_matching_taz_group_by_text(extracted.locality, allow_prefix_strip=True)
                        fallback_label = extracted.locality
                    if fallback_match is None:
                        # Try leading prefix token of place_name (e.g. "Udhna Darwaja" -> "Udhna")
                        place_norm = normalize_for_matching(extracted.place_name or extracted.normalized_text)
                        p_tokens = place_norm.split()
                        if len(p_tokens) >= 2 and len(p_tokens[0]) >= 4:
                            cand_match = self._find_matching_taz_group_by_text(p_tokens[0], allow_prefix_strip=False)
                            if cand_match is not None and cand_match[1] >= 0.90:
                                fallback_match = cand_match
                                fallback_label = p_tokens[0].title()
                    if fallback_match is not None:
                        parent_cand, parent_quality = fallback_match
                        # Also prefer parent locality when a fuzzy gazetteer match landed outside the parent TAZ(s)
                        should_override = (
                            top_cand is None
                            or status == "unmatched"
                            or not top_cand.spatially_compatible
                            or self.spatial_assigner is None
                        )
                        if not should_override and top_cand is not None:
                            probe = self.spatial_assigner.assign(
                                lat=top_cand.latitude,
                                lon=top_cand.longitude,
                                max_nearest_distance_m=0.0,
                            )
                            parent_ids = set(parent_cand.metadata.get("matched_taz_ids") or [])
                            if probe.taz_id is None or probe.taz_id not in parent_ids:
                                should_override = True
                        if should_override:
                            parent_cand.spatially_compatible = True
                            parent_cand.score = round(min(0.82, 0.58 + 0.22 * parent_quality), 4)
                            parent_cand.score_breakdown = {
                                "name_similarity": round(parent_quality * 0.85, 4),
                                "context_consistency": 1.0,
                                "entity_type": 0.8,
                                "geo_relevance": 1.0,
                                "spatial_compatibility": 1.0,
                                "source_reliability": 0.80,
                            }
                            parent_cand.metadata["parent_locality_fallback"] = fallback_label
                            ranked = [parent_cand] + [c for c in ranked if c is not parent_cand]
                            status = "ambiguous"
                            confidence = parent_cand.score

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

        qs_base = LocationEntity.objects.all()
        if extracted.city:
            city_norm = normalize_for_matching(extracted.city)
            city_qs = qs_base.filter(Q(city__iexact=extracted.city) | Q(city__icontains=city_norm))
            if city_qs.filter(entity_q).exists():
                qs_base = city_qs
        elif extracted.state:
            state_qs = qs_base.filter(state__iexact=extracted.state)
            if state_qs.filter(entity_q).exists():
                qs_base = state_qs

        # Prioritize exact matches -> prefix matches -> contains -> token matches
        entities: List[LocationEntity] = []
        seen_ids = set()

        def _append_qs(qs, limit: int):
            for ent in qs.prefetch_related("aliases")[:limit]:
                if ent.id not in seen_ids:
                    entities.append(ent)
                    seen_ids.add(ent.id)

        _append_qs(qs_base.filter(normalized_name=place_norm), 10)
        _append_qs(qs_base.filter(normalized_name__startswith=place_norm), 15)
        _append_qs(qs_base.filter(normalized_name__icontains=place_norm), 15)
        if extracted.pincode:
            _append_qs(LocationEntity.objects.filter(pincode=extracted.pincode), 10)
        if len(entities) < 25:
            _append_qs(qs_base.filter(entity_q), 25 - len(entities))

        # Also check LocationAlias matches (exact first, then contains)
        alias_exact = LocationAlias.objects.filter(normalized_alias=place_norm).select_related("location_entity")[:10]
        alias_partial = LocationAlias.objects.filter(normalized_alias__icontains=place_norm).select_related("location_entity")[:15]
        for am in list(alias_exact) + list(alias_partial):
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

    @staticmethod
    def _clean_taz_name(name: str) -> str:
        """Strip boilerplate tokens like '(Part)', 'TPS - 3', '?' from TAZ ward names before matching."""
        cleaned = re.sub(r"\(\s*part\s*\)", " ", str(name or ""), flags=re.IGNORECASE)
        cleaned = re.sub(r"\btps\s*[-–]?\s*\d*\b", " ", cleaned, flags=re.IGNORECASE)
        cleaned = cleaned.replace("?", " ")
        return normalize_for_matching(cleaned)

    def _find_matching_taz_group(self, extracted: ExtractedLocation) -> Optional[Tuple[GeoCandidate, float]]:
        """Find one or more TAZ boundaries whose names match the query (exact, phonetic, or compound).

        Returns (GeoCandidate_with_matched_taz_ids, match_quality) or None.
        """
        return self._find_matching_taz_group_by_text(
            extracted.place_name or extracted.normalized_text,
            allow_prefix_strip=False,
        )

    def _find_matching_taz_group_by_text(
        self,
        raw_query: str,
        allow_prefix_strip: bool = False,
    ) -> Optional[Tuple[GeoCandidate, float]]:
        if self.dataset is None:
            return None
        query_norm = normalize_for_matching(raw_query)
        if not query_norm or len(query_norm) < 3 or query_norm.isdigit():
            return None
        # Strip trailing generic suffix when checking parent localities (e.g. "Adajan Gam" -> "Adajan")
        q_tokens = query_norm.split()
        q_compact = query_norm.replace(" ", "")
        q_phonetic = phonetic_key_india(query_norm)
        q_phonetic_compact = q_phonetic.replace(" ", "")
        q_token_sorted = " ".join(sorted(q_tokens))

        # Cache boundary metadata per dataset on this resolver instance
        if not hasattr(self, "_taz_boundary_cache"):
            self._taz_boundary_cache = [
                b for b in TAZBoundary.objects.filter(dataset=self.dataset)
                if b.centroid_lat is not None and b.centroid_lon is not None and b.taz_name
            ]

        exact_hits: List[Tuple[TAZBoundary, float]] = []
        compound_hits: List[Tuple[TAZBoundary, float]] = []

        for b in self._taz_boundary_cache:
            raw_clean = self._clean_taz_name(b.taz_name)
            if not raw_clean or raw_clean.isdigit():
                continue

            # Exact normalized, compact ("Mota Varachha" == "Motavarachha"), or reordered token match
            b_tokens = raw_clean.split()
            b_compact = raw_clean.replace(" ", "")
            b_token_sorted = " ".join(sorted(b_tokens))
            if raw_clean == query_norm or b_compact == q_compact or b_token_sorted == q_token_sorted:
                exact_hits.append((b, 1.0))
                continue

            # Exact phonetic match for 5+ char names ("Udhna" == "Udhana", "Pasodara" == "Pasodra",
            # "Begampura" == "Begumpura", "Chikuvadi" == "Chikuwadi", "Abhva" == "Abhava").
            # Skip short names (<5 chars) so "Pal" doesn't collide with "Pali".
            if len(query_norm) >= 5 and len(raw_clean) >= 5:
                b_phonetic = phonetic_key_india(raw_clean)
                b_phonetic_compact = b_phonetic.replace(" ", "")
                if q_phonetic and b_phonetic and (q_phonetic == b_phonetic or q_phonetic_compact == b_phonetic_compact):
                    exact_hits.append((b, 0.94))
                    continue
            else:
                b_phonetic = phonetic_key_india(raw_clean)

            # Compound ward/zone name containing the whole query token (e.g. "Bharthana Vesu", "TPS - 2 Nanpura",
            # "Motavarachha" / "Nanavarachha" for "Varachha", "TPS - 3 Katargam Gotalawadi" for "Katargam")
            if len(query_norm) >= 4:
                if f" {query_norm} " in f" {raw_clean} ":
                    compound_hits.append((b, 0.88))
                    continue
                if len(q_tokens) == 1 and any(
                    tok.endswith(query_norm) and tok in (f"mota{query_norm}", f"nana{query_norm}", f"new{query_norm}", f"old{query_norm}")
                    for tok in b_tokens
                ):
                    compound_hits.append((b, 0.90))
                    continue
                # Strip trailing directional/landmark word in query ("Katargam Darwaja" -> match "Katargam")
                if len(q_tokens) >= 2 and (q_tokens[0] == raw_clean or phonetic_key_india(q_tokens[0]) == b_phonetic) and len(q_tokens[0]) >= 5:
                    compound_hits.append((b, 0.85))
                    continue

        # Retry without trailing village/area suffix ("Punagam" -> "Puna", "Parvatgam" -> "Parvat",
        # "Adajan Gam" -> "Adajan")
        if not exact_hits and not compound_hits:
            if allow_prefix_strip and len(q_tokens) >= 2:
                if q_tokens[-1] in ("gam", "gaon", "gram", "area", "zone", "ward", "road", "circle", "gate", "darwaja"):
                    return self._find_matching_taz_group_by_text(" ".join(q_tokens[:-1]), allow_prefix_strip=False)
            if len(q_tokens) == 1:
                for suf in ("gam", "gaon", "gram"):
                    if query_norm.endswith(suf) and len(query_norm) - len(suf) >= 4:
                        return self._find_matching_taz_group_by_text(query_norm[:-len(suf)], allow_prefix_strip=False)

        # If we have exact/phonetic matches, prefer them; also include any direct compound hits
        # for multi-TAZ awareness only when they share the exact query word cleanly.
        if exact_hits:
            matched_pairs = exact_hits + [(b, s) for b, s in compound_hits if s >= 0.88]
            best_score = max(s for _, s in matched_pairs)
        elif compound_hits:
            matched_pairs = compound_hits
            best_score = max(s for _, s in matched_pairs)
        else:
            return None

        # Deduplicate & sort by area descending
        seen = set()
        unique_boundaries: List[TAZBoundary] = []
        for b, _ in matched_pairs:
            if b.taz_id not in seen:
                seen.add(b.taz_id)
                unique_boundaries.append(b)
        unique_boundaries.sort(key=lambda b: float(b.area_sq_km or 0.0), reverse=True)

        total_area = sum(float(b.area_sq_km or 0.0) for b in unique_boundaries)
        if total_area > 0:
            lat = sum(b.centroid_lat * float(b.area_sq_km or 0.0) for b in unique_boundaries) / total_area
            lon = sum(b.centroid_lon * float(b.area_sq_km or 0.0) for b in unique_boundaries) / total_area
        else:
            lat = sum(b.centroid_lat for b in unique_boundaries) / len(unique_boundaries)
            lon = sum(b.centroid_lon for b in unique_boundaries) / len(unique_boundaries)

        primary = unique_boundaries[0]
        display_name = (
            primary.taz_name
            if len(unique_boundaries) == 1
            else f"{raw_query or primary.taz_name} ({len(unique_boundaries)} TAZs)"
        )
        cand = GeoCandidate(
            name=display_name,
            latitude=lat,
            longitude=lon,
            source="taz_secondary",
            source_identifier=f"{self.dataset.id}:{','.join(b.taz_id for b in unique_boundaries)}",
            entity_type="locality",
            city=self.context_city,
            state=self.context_state,
            geocoder_confidence=best_score,
            license="User-uploaded TAZ GeoJSON",
            metadata={
                "taz_id": primary.taz_id,
                "matched_taz_ids": [b.taz_id for b in unique_boundaries],
                "secondary_fallback": True,
            },
        )
        return cand, best_score

    def _search_taz_boundaries(self, extracted: ExtractedLocation) -> List[GeoCandidate]:
        """Last-resort secondary candidates from the uploaded TAZ dataset (never hardcoded)."""
        match = self._find_matching_taz_group(extracted)
        return [match[0]] if match else []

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
