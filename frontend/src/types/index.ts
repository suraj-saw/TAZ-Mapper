export interface TAZDataset {
  id: string;
  dataset_name: string;
  description: string;
  source_filename: string;
  coordinate_reference_system: string;
  feature_count: number;
  valid_feature_count: number;
  invalid_feature_count: number;
  bounds: number[];
  centroid_lat: number | null;
  centroid_lon: number | null;
  id_field: string;
  name_field: string;
  default_state: string;
  default_city: string;
  processing_status: string;
  error_message: string;
  uploaded_at: string;
}

export interface GeoJSONPreview {
  type: string;
  feature_count: number;
  properties_keys: string[];
  guessed_id_field: string | null;
  guessed_name_field: string | null;
  sample_properties: Record<string, unknown>[];
}

export interface ODPreview {
  columns: string[];
  sheets: string[];
  selected_sheet: string;
  guessed_origin_column: string;
  guessed_destination_column: string;
  preview_rows: Record<string, string>[];
}

export interface ODUpload {
  id: string;
  dataset: string;
  dataset_name: string;
  filename: string;
  file_format: string;
  sheet_name: string;
  origin_column: string;
  destination_column: string;
  available_columns: string[];
  context_state: string;
  context_city: string;
  road_policy: "representative_point" | "max_length_overlap" | "length_weighted";
  locality_policy: "centroid" | "max_area_overlap" | "area_weighted";
  max_nearest_distance_m: number;
  total_rows: number;
  unique_locations: number;
  cache_hits: number;
  resolved_locations: number;
  mapped_records: number;
  ambiguous_records: number;
  unmatched_records: number;
  outside_records: number;
  method_breakdown: Record<string, number>;
  confidence_breakdown: Record<string, number>;
  processing_status: "uploaded" | "queued" | "processing" | "completed" | "failed";
  progress_percent: number;
  current_stage: string;
  processing_time_seconds: number | null;
  error_message: string;
  uploaded_at: string;
  completed_at: string | null;
  preview?: ODPreview;
}

export interface WeightedAssignment {
  taz_id: string;
  taz_name: string;
  weight: number;
}

export interface MappingResultRow {
  id: number;
  row_index: number;
  original_origin: string;
  original_destination: string;
  origin_taz_id: string | null;
  origin_taz_name: string | null;
  origin_resolved_name: string;
  origin_lat: number | null;
  origin_lon: number | null;
  origin_confidence: number;
  origin_mapping_method: string;
  origin_status: string;
  origin_weighted_assignments: WeightedAssignment[];
  origin_notes: string;
  destination_taz_id: string | null;
  destination_taz_name: string | null;
  destination_resolved_name: string;
  destination_lat: number | null;
  destination_lon: number | null;
  destination_confidence: number;
  destination_mapping_method: string;
  destination_status: string;
  destination_weighted_assignments: WeightedAssignment[];
  destination_notes: string;
  resolution_status: string;
}

export interface MapPoint {
  role: "origin" | "destination";
  label: string;
  lat: number;
  lon: number;
  taz_id: string | null;
  taz_name: string | null;
  confidence: number;
  method: string;
  status: string;
}

export interface HealthResponse {
  status: string;
  postgis_enabled: boolean;
  pelias: {
    available: boolean;
    base_url?: string;
    reason?: string;
  };
}
