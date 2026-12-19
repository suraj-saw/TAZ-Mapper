import type {
  GeoJSONPreview,
  HealthResponse,
  MapPoint,
  MappingResultRow,
  ODUpload,
  TAZDataset,
} from "../types";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.error || err.detail || JSON.stringify(err);
    } catch {
      // keep default message
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  async health(): Promise<HealthResponse> {
    const res = await fetch(`${API_BASE}/health/`);
    return handleResponse<HealthResponse>(res);
  },

  async listDatasets(): Promise<TAZDataset[]> {
    const res = await fetch(`${API_BASE}/taz/datasets/`);
    const data = await handleResponse<{ results?: TAZDataset[] } | TAZDataset[]>(res);
    return Array.isArray(data) ? data : data.results || [];
  },

  async previewGeoJSON(file: File): Promise<GeoJSONPreview> {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${API_BASE}/taz/datasets/preview/`, { method: "POST", body: form });
    return handleResponse<GeoJSONPreview>(res);
  },

  async uploadTAZ(params: {
    file: File;
    dataset_name: string;
    id_field: string;
    name_field: string;
    default_state: string;
    default_city: string;
  }): Promise<TAZDataset> {
    const form = new FormData();
    form.append("file", params.file);
    form.append("dataset_name", params.dataset_name);
    form.append("id_field", params.id_field);
    form.append("name_field", params.name_field);
    form.append("default_state", params.default_state);
    form.append("default_city", params.default_city);
    const res = await fetch(`${API_BASE}/taz/datasets/upload/`, { method: "POST", body: form });
    return handleResponse<TAZDataset>(res);
  },

  async getTAZGeoJSON(datasetId: string): Promise<GeoJSON.FeatureCollection> {
    const res = await fetch(`${API_BASE}/taz/datasets/${datasetId}/geojson/`);
    return handleResponse<GeoJSON.FeatureCollection>(res);
  },

  async deleteDataset(datasetId: string): Promise<void> {
    const res = await fetch(`${API_BASE}/taz/datasets/${datasetId}/`, { method: "DELETE" });
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try {
        const err = await res.json();
        msg = err.error || err.detail || JSON.stringify(err);
      } catch {
        // keep default message
      }
      throw new Error(msg);
    }
  },

  async listUploads(datasetId?: string): Promise<ODUpload[]> {
    const url = datasetId ? `${API_BASE}/od/uploads/?dataset=${datasetId}` : `${API_BASE}/od/uploads/`;
    const res = await fetch(url);
    const data = await handleResponse<{ results?: ODUpload[] } | ODUpload[]>(res);
    return Array.isArray(data) ? data : data.results || [];
  },

  async uploadOD(file: File, datasetId: string): Promise<ODUpload> {
    const form = new FormData();
    form.append("file", file);
    form.append("dataset_id", datasetId);
    const res = await fetch(`${API_BASE}/od/uploads/upload/`, { method: "POST", body: form });
    return handleResponse<ODUpload>(res);
  },

  async getUpload(uploadId: string): Promise<ODUpload> {
    const res = await fetch(`${API_BASE}/od/uploads/${uploadId}/`);
    return handleResponse<ODUpload>(res);
  },

  async runMapping(
    uploadId: string,
    config: {
      origin_column: string;
      destination_column: string;
      context_state: string;
      context_city: string;
      road_policy: string;
      locality_policy: string;
      max_nearest_distance_m: number;
    }
  ): Promise<ODUpload> {
    const res = await fetch(`${API_BASE}/od/uploads/${uploadId}/run/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    return handleResponse<ODUpload>(res);
  },

  async getResults(
    uploadId: string,
    params: { status?: string; search?: string; page?: number } = {}
  ): Promise<{ count: number; results: MappingResultRow[] }> {
    const qs = new URLSearchParams();
    if (params.status && params.status !== "all") qs.set("status", params.status);
    if (params.search) qs.set("search", params.search);
    if (params.page) qs.set("page", String(params.page));
    const res = await fetch(`${API_BASE}/od/uploads/${uploadId}/results/?${qs.toString()}`);
    return handleResponse<{ count: number; results: MappingResultRow[] }>(res);
  },

  async getMapPoints(uploadId: string): Promise<{ points: MapPoint[] }> {
    const res = await fetch(`${API_BASE}/od/uploads/${uploadId}/map-points/`);
    return handleResponse<{ points: MapPoint[] }>(res);
  },

  exportUrl(uploadId: string, format: "xlsx" | "csv" | "weighted_csv"): string {
    return `${API_BASE}/od/uploads/${uploadId}/export/?file_format=${format}`;
  },

  async testResolve(payload: { query: string; dataset_id?: string; state?: string; city?: string }) {
    const res = await fetch(`${API_BASE}/gazetteer/entities/resolve-test/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return handleResponse<Record<string, unknown>>(res);
  },
};
