import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Download,
  FileSpreadsheet,
  Globe2,
  Layers,
  Loader2,
  MapPin,
  Play,
  RefreshCw,
  Search,
  Upload,
  X,
} from "lucide-react";
import { api } from "./services/api";
import { StepIndicator } from "./components/StepIndicator";
import { TAZMap } from "./components/TAZMap";
import type {
  GeoJSONPreview,
  HealthResponse,
  MapPoint,
  MappingResultRow,
  ODPreview,
  ODUpload,
  TAZDataset,
} from "./types";

const INDIAN_STATES = [
  "",
  "Andhra Pradesh",
  "Bihar",
  "Delhi",
  "Goa",
  "Gujarat",
  "Haryana",
  "Karnataka",
  "Kerala",
  "Madhya Pradesh",
  "Maharashtra",
  "Odisha",
  "Punjab",
  "Rajasthan",
  "Tamil Nadu",
  "Telangana",
  "Uttar Pradesh",
  "Uttarakhand",
  "West Bengal",
];

function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    mapped: "bg-emerald-50 text-emerald-700 border-emerald-200",
    ambiguous: "bg-amber-50 text-amber-700 border-amber-200",
    partial: "bg-amber-50 text-amber-700 border-amber-200",
    outside_boundary: "bg-orange-50 text-orange-700 border-orange-200",
    unmatched: "bg-red-50 text-red-700 border-red-200",
    invalid_geometry: "bg-slate-100 text-slate-600 border-slate-300",
  };
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${styles[status] || styles.unmatched}`}>
      {status.replace(/_/g, " ")}
    </span>
  );
}

export default function App() {
  const [step, setStep] = useState(1);
  const [maxReachedStep, setMaxReachedStep] = useState(1);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Step 1: TAZ Dataset state
  const [datasets, setDatasets] = useState<TAZDataset[]>([]);
  const [selectedDataset, setSelectedDataset] = useState<TAZDataset | null>(null);
  const [tazFile, setTazFile] = useState<File | null>(null);
  const [tazPreview, setTazPreview] = useState<GeoJSONPreview | null>(null);
  const [datasetName, setDatasetName] = useState("");
  const [idField, setIdField] = useState("");
  const [nameField, setNameField] = useState("");
  const [defaultState, setDefaultState] = useState("");
  const [defaultCity, setDefaultCity] = useState("");
  const [tazGeoJson, setTazGeoJson] = useState<GeoJSON.FeatureCollection | null>(null);
  const [deletingDatasetId, setDeletingDatasetId] = useState<string | null>(null);

  // Step 2: OD Upload state
  const [odFile, setOdFile] = useState<File | null>(null);
  const [currentUpload, setCurrentUpload] = useState<ODUpload | null>(null);
  const [odPreview, setOdPreview] = useState<ODPreview | null>(null);
  const [originCol, setOriginCol] = useState("");
  const [destCol, setDestCol] = useState("");

  // Step 3: Context & Policy state
  const [ctxState, setCtxState] = useState("");
  const [ctxCity, setCtxCity] = useState("");
  const [roadPolicy, setRoadPolicy] = useState("max_length_overlap");
  const [localityPolicy, setLocalityPolicy] = useState("max_area_overlap");
  const [maxNearestM, setMaxNearestM] = useState(1500);

  // Step 5: Dashboard state
  const [results, setResults] = useState<MappingResultRow[]>([]);
  const [resultsCount, setResultsCount] = useState(0);
  const [resultFilter, setResultFilter] = useState("all");
  const [resultSearch, setResultSearch] = useState("");
  const [mapPoints, setMapPoints] = useState<MapPoint[]>([]);

  // Initial load
  useEffect(() => {
    api.health().then(setHealth).catch(() => {});
    api.listDatasets().then((list) => {
      setDatasets(list);
      if (list.length > 0 && !selectedDataset) {
        setSelectedDataset(list[0]);
        setCtxState(list[0].default_state || "");
        setCtxCity(list[0].default_city || "");
        setMaxReachedStep(2);
      }
    }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Poll job status while processing
  useEffect(() => {
    if (!currentUpload) return;
    if (currentUpload.processing_status !== "queued" && currentUpload.processing_status !== "processing") {
      return;
    }
    const timer = setInterval(async () => {
      try {
        const fresh = await api.getUpload(currentUpload.id);
        setCurrentUpload(fresh);
        if (fresh.processing_status === "completed") {
          clearInterval(timer);
          await loadDashboardData(fresh.id, fresh.dataset);
          setMaxReachedStep(6);
          setStep(5);
        } else if (fresh.processing_status === "failed") {
          clearInterval(timer);
          setError(fresh.error_message || "Mapping job failed.");
        }
      } catch (err) {
        clearInterval(timer);
        setError(err instanceof Error ? err.message : "Failed to poll job status.");
      }
    }, 1500);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUpload?.id, currentUpload?.processing_status]);

  async function loadDashboardData(uploadId: string, datasetId: string) {
    try {
      const [resData, ptsData, geo] = await Promise.all([
        api.getResults(uploadId, { status: resultFilter, search: resultSearch }),
        api.getMapPoints(uploadId),
        api.getTAZGeoJSON(datasetId),
      ]);
      setResults(resData.results);
      setResultsCount(resData.count);
      setMapPoints(ptsData.points);
      setTazGeoJson(geo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dashboard data.");
    }
  }

  async function handleSelectTazFile(file: File | null) {
    setTazFile(file);
    setError(null);
    if (!file) return;
    setDatasetName(file.name.replace(/\.(geo)?json$/i, ""));
    try {
      setBusy(true);
      const preview = await api.previewGeoJSON(file);
      setTazPreview(preview);
      setIdField(preview.guessed_id_field || "");
      setNameField(preview.guessed_name_field || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid GeoJSON file.");
    } finally {
      setBusy(false);
    }
  }

  async function handleImportTAZ() {
    if (!tazFile) return;
    try {
      setBusy(true);
      setError(null);
      const ds = await api.uploadTAZ({
        file: tazFile,
        dataset_name: datasetName || tazFile.name,
        id_field: idField,
        name_field: nameField,
        default_state: defaultState,
        default_city: defaultCity,
      });
      setDatasets((prev) => [ds, ...prev]);
      setSelectedDataset(ds);
      setCtxState(ds.default_state);
      setCtxCity(ds.default_city);
      setMaxReachedStep((m) => Math.max(m, 2));
      setStep(2);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to import TAZ dataset.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteDataset(ds: TAZDataset) {
    const confirmed = window.confirm(
      `Delete TAZ dataset "${ds.dataset_name}" (${ds.valid_feature_count} zones)? Any associated OD uploads and mapping results will also be deleted.`
    );
    if (!confirmed) return;

    try {
      setDeletingDatasetId(ds.id);
      setError(null);
      await api.deleteDataset(ds.id);
      const remaining = datasets.filter((d) => d.id !== ds.id);
      setDatasets(remaining);

      if (selectedDataset?.id === ds.id) {
        const next = remaining[0] || null;
        setSelectedDataset(next);
        setCtxState(next?.default_state || "");
        setCtxCity(next?.default_city || "");
        setTazGeoJson(null);
        setCurrentUpload(null);
        setOdPreview(null);
        setOdFile(null);
        setResults([]);
        setResultsCount(0);
        setMapPoints([]);
        if (!next) {
          setMaxReachedStep(1);
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete TAZ dataset.");
    } finally {
      setDeletingDatasetId(null);
    }
  }

  async function handleUploadOD() {
    if (!odFile || !selectedDataset) return;
    try {
      setBusy(true);
      setError(null);
      const up = await api.uploadOD(odFile, selectedDataset.id);
      setCurrentUpload(up);
      setOdPreview(up.preview || null);
      setOriginCol(up.origin_column);
      setDestCol(up.destination_column);
      setMaxReachedStep((m) => Math.max(m, 3));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to upload OD file.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRunMapping() {
    if (!currentUpload) return;
    try {
      setBusy(true);
      setError(null);
      setMaxReachedStep((m) => Math.max(m, 4));
      setStep(4);
      const updated = await api.runMapping(currentUpload.id, {
        origin_column: originCol,
        destination_column: destCol,
        context_state: ctxState,
        context_city: ctxCity,
        road_policy: roadPolicy,
        locality_policy: localityPolicy,
        max_nearest_distance_m: maxNearestM,
      });
      setCurrentUpload(updated);
      if (updated.processing_status === "completed") {
        await loadDashboardData(updated.id, updated.dataset);
        setMaxReachedStep(6);
        setStep(5);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Mapping execution failed.");
    } finally {
      setBusy(false);
    }
  }

  async function refreshResults(status = resultFilter, search = resultSearch) {
    if (!currentUpload) return;
    const resData = await api.getResults(currentUpload.id, { status, search });
    setResults(resData.results);
    setResultsCount(resData.count);
  }

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Header */}
      <header className="border-b border-slate-200 bg-white px-6 py-4">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <Globe2 className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">
                OD-to-TAZ Mapping Platform for India
              </h1>
              <p className="text-xs text-slate-500">
                Geospatial entity resolution, Pelias geocoding, NLP extraction &amp; PostGIS spatial assignment
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-medium ${
                health?.postgis_enabled
                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : "border-slate-200 bg-slate-100 text-slate-600"
              }`}
            >
              <Database className="h-3.5 w-3.5" />
              {health?.postgis_enabled ? "PostGIS Active" : "Local Spatial Mode"}
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-medium ${
                health?.pelias?.available
                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : "border-amber-200 bg-amber-50 text-amber-700"
              }`}
            >
              <MapPin className="h-3.5 w-3.5" />
              {health?.pelias?.available ? "Pelias Online" : "Gazetteer Fallback"}
            </span>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl">
        <StepIndicator
          currentStep={step}
          maxReachedStep={maxReachedStep}
          onSelectStep={(s) => setStep(s)}
        />

        <main className="p-6">
          {error && (
            <div className="mb-5 flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="flex-1">{error}</div>
              <button type="button" onClick={() => setError(null)} className="text-xs font-semibold underline">
                Dismiss
              </button>
            </div>
          )}

          {/* STEP 1: UPLOAD TAZ GEOJSON */}
          {step === 1 && (
            <div className="grid gap-6 lg:grid-cols-3">
              <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-2">
                <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                  <Layers className="h-4 w-4 text-indigo-600" />
                  Upload TAZ GeoJSON Boundaries
                </h2>
                <p className="mt-1 text-xs text-slate-500">
                  Upload any city or region TAZ polygon dataset (FeatureCollection). Each dataset is isolated by its own ID.
                </p>

                <label className="mt-4 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 px-6 py-8 text-center transition hover:border-indigo-400 hover:bg-indigo-50/40">
                  <Upload className="h-7 w-7 text-slate-400" />
                  <span className="mt-2 text-sm font-medium text-slate-700">
                    {tazFile ? tazFile.name : "Choose a .geojson or .json file"}
                  </span>
                  <span className="mt-1 text-xs text-slate-500">EPSG:4326 or any standard CRS (auto-reprojected)</span>
                  <input
                    type="file"
                    accept=".geojson,.json"
                    className="hidden"
                    onChange={(e) => handleSelectTazFile(e.target.files?.[0] || null)}
                  />
                </label>

                {tazPreview && (
                  <div className="mt-5 space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
                    <div className="flex items-center justify-between text-xs text-slate-600">
                      <span>Detected <strong>{tazPreview.feature_count}</strong> features</span>
                      <span>Properties: {tazPreview.properties_keys.join(", ")}</span>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <div>
                        <label className="block text-xs font-medium text-slate-700">Dataset Name</label>
                        <input
                          value={datasetName}
                          onChange={(e) => setDatasetName(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                          placeholder="e.g., City Study Area 2026"
                        />
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <label className="block text-xs font-medium text-slate-700">TAZ ID Field</label>
                          <select
                            value={idField}
                            onChange={(e) => setIdField(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-sm"
                          >
                            {tazPreview.properties_keys.map((k) => (
                              <option key={k} value={k}>{k}</option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label className="block text-xs font-medium text-slate-700">TAZ Name Field</label>
                          <select
                            value={nameField}
                            onChange={(e) => setNameField(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-sm"
                          >
                            {tazPreview.properties_keys.map((k) => (
                              <option key={k} value={k}>{k}</option>
                            ))}
                          </select>
                        </div>
                      </div>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <div>
                        <label className="block text-xs font-medium text-slate-700">Default State (Optional)</label>
                        <select
                          value={defaultState}
                          onChange={(e) => setDefaultState(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                        >
                          {INDIAN_STATES.map((st) => (
                            <option key={st} value={st}>{st || "Auto-detect from GeoJSON extent"}</option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-slate-700">Default City (Optional)</label>
                        <input
                          value={defaultCity}
                          onChange={(e) => setDefaultCity(e.target.value)}
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                          placeholder="e.g., Surat, Pune, Ahmedabad"
                        />
                      </div>
                    </div>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={handleImportTAZ}
                      className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
                    >
                      {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                      Validate &amp; Import TAZ Dataset
                    </button>
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
                <h3 className="text-sm font-semibold text-slate-900">Existing TAZ Datasets</h3>
                <p className="mt-1 text-xs text-slate-500">Select an isolated dataset to continue.</p>
                <div className="mt-4 space-y-2">
                  {datasets.length === 0 && (
                    <div className="rounded-lg bg-slate-50 p-4 text-center text-xs text-slate-400">
                      No TAZ datasets uploaded yet.
                    </div>
                  )}
                  {datasets.map((ds) => {
                    const active = selectedDataset?.id === ds.id;
                    const isDeleting = deletingDatasetId === ds.id;
                    return (
                      <div key={ds.id} className="group relative">
                        <button
                          type="button"
                          disabled={isDeleting}
                          onClick={() => {
                            setSelectedDataset(ds);
                            setCtxState(ds.default_state || "");
                            setCtxCity(ds.default_city || "");
                            setMaxReachedStep((m) => Math.max(m, 2));
                            setStep(2);
                          }}
                          className={`w-full rounded-lg border p-3 pr-9 text-left transition disabled:opacity-60 ${
                            active
                              ? "border-indigo-500 bg-indigo-50/60"
                              : "border-slate-200 hover:border-indigo-300 hover:bg-slate-50"
                          }`}
                        >
                          <div className="text-sm font-semibold text-slate-900">{ds.dataset_name}</div>
                          <div className="mt-0.5 text-xs text-slate-500">
                            {ds.valid_feature_count} zones &middot; {ds.coordinate_reference_system}
                          </div>
                          {(ds.default_city || ds.default_state) && (
                            <div className="mt-1 text-[11px] text-indigo-700">
                              {[ds.default_city, ds.default_state].filter(Boolean).join(", ")}
                            </div>
                          )}
                        </button>
                        <button
                          type="button"
                          disabled={isDeleting}
                          aria-label={`Delete ${ds.dataset_name}`}
                          title="Delete dataset"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteDataset(ds);
                          }}
                          className={`absolute right-2 top-2 rounded-md p-1 text-slate-400 transition hover:bg-red-50 hover:text-red-600 focus:opacity-100 focus:outline-none focus:ring-2 focus:ring-red-300 ${
                            isDeleting ? "opacity-100" : "opacity-0 group-hover:opacity-100"
                          }`}
                        >
                          {isDeleting ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <X className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {/* STEP 2: UPLOAD OD EXCEL/CSV */}
          {step === 2 && selectedDataset && (
            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
                    <FileSpreadsheet className="h-4 w-4 text-indigo-600" />
                    Upload Origin-Destination File (Excel / CSV)
                  </h2>
                  <p className="mt-1 text-xs text-slate-500">
                    Target TAZ Dataset: <strong>{selectedDataset.dataset_name}</strong> ({selectedDataset.valid_feature_count} zones)
                  </p>
                </div>
              </div>

              <label className="mt-4 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 px-6 py-8 text-center transition hover:border-indigo-400 hover:bg-indigo-50/40">
                <Upload className="h-7 w-7 text-slate-400" />
                <span className="mt-2 text-sm font-medium text-slate-700">
                  {odFile ? odFile.name : "Choose an .xlsx, .xls, or .csv file"}
                </span>
                <span className="mt-1 text-xs text-slate-500">
                  All original columns and rows are preserved verbatim in the exported file.
                </span>
                <input
                  type="file"
                  accept=".xlsx,.xls,.csv"
                  className="hidden"
                  onChange={(e) => setOdFile(e.target.files?.[0] || null)}
                />
              </label>

              <div className="mt-4">
                <button
                  type="button"
                  disabled={!odFile || busy}
                  onClick={handleUploadOD}
                  className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
                >
                  {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                  Upload &amp; Preview Columns
                </button>
              </div>

              {odPreview && currentUpload && (
                <div className="mt-6 space-y-4">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-medium text-slate-700">Origin Column</label>
                      <select
                        value={originCol}
                        onChange={(e) => setOriginCol(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      >
                        {odPreview.columns.map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700">Destination Column</label>
                      <select
                        value={destCol}
                        onChange={(e) => setDestCol(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      >
                        {odPreview.columns.map((c) => (
                          <option key={c} value={c}>{c}</option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <div className="overflow-x-auto rounded-lg border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-xs">
                      <thead className="bg-slate-50">
                        <tr>
                          {odPreview.columns.map((c) => (
                            <th key={c} className="px-3 py-2 text-left font-semibold text-slate-700">{c}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {odPreview.preview_rows.slice(0, 6).map((row, idx) => (
                          <tr key={idx}>
                            {odPreview.columns.map((c) => (
                              <td key={c} className="px-3 py-2 text-slate-600">{row[c]}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <button
                    type="button"
                    onClick={() => setStep(3)}
                    className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
                  >
                    Continue to Geographical Context &amp; Policies
                  </button>
                </div>
              )}
            </div>
          )}

          {/* STEP 3: CONTEXT & SPATIAL POLICIES */}
          {step === 3 && currentUpload && (
            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-base font-semibold text-slate-900">
                Configure Geographical Context &amp; Spatial Assignment Policies
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                The TAZ dataset extent is automatically used to bias geocoding searches. Configure fallback policies for roads and broad localities intersecting multiple TAZs.
              </p>

              <div className="mt-5 grid gap-4 md:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-slate-700">State Bias (Optional)</label>
                  <select
                    value={ctxState}
                    onChange={(e) => setCtxState(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  >
                    {INDIAN_STATES.map((st) => (
                      <option key={st} value={st}>{st || "Use TAZ bounding box only"}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700">City / Region Bias (Optional)</label>
                  <input
                    value={ctxCity}
                    onChange={(e) => setCtxCity(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                    placeholder="e.g., Surat"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700">Road Intersection Policy</label>
                  <select
                    value={roadPolicy}
                    onChange={(e) => setRoadPolicy(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  >
                    <option value="max_length_overlap">Maximum Road-Length Overlap (Default)</option>
                    <option value="representative_point">Representative Point Assignment</option>
                    <option value="length_weighted">Length-Weighted Multi-TAZ Distribution</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700">Broad Locality Overlap Policy</label>
                  <select
                    value={localityPolicy}
                    onChange={(e) => setLocalityPolicy(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  >
                    <option value="max_area_overlap">Maximum Polygon Area Overlap (Default)</option>
                    <option value="centroid">Locality Centroid Assignment</option>
                    <option value="area_weighted">Area-Weighted Multi-TAZ Distribution</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700">
                    Nearest-Polygon Fallback Threshold (meters)
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={10000}
                    value={maxNearestM}
                    onChange={(e) => setMaxNearestM(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                  <span className="mt-1 block text-[11px] text-slate-500">
                    Points beyond this distance are marked <code>outside_boundary</code> instead of being silently misassigned.
                  </span>
                </div>
              </div>

              <div className="mt-6 flex items-center gap-3">
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleRunMapping}
                  className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
                >
                  <Play className="h-4 w-4" />
                  Run Automated Mapping
                </button>
              </div>
            </div>
          )}

          {/* STEP 4: PROCESSING PROGRESS */}
          {step === 4 && currentUpload && (
            <div className="mx-auto max-w-2xl rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm">
              <Loader2 className="mx-auto h-10 w-10 animate-spin text-indigo-600" />
              <h2 className="mt-4 text-lg font-semibold text-slate-900">
                {currentUpload.current_stage || "Processing OD Locations..."}
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Deduplicating unique location descriptions, checking persistent geocoding cache, resolving entities, and running spatial assignments.
              </p>

              <div className="mt-6 h-3 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className="h-full rounded-full bg-indigo-600 transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.round(currentUpload.progress_percent))}%` }}
                />
              </div>
              <div className="mt-2 flex justify-between text-xs text-slate-600">
                <span>{Math.round(currentUpload.progress_percent)}%</span>
                <span>
                  {currentUpload.unique_locations} unique / {currentUpload.total_rows} OD rows &middot; {currentUpload.cache_hits} cache hits
                </span>
              </div>
            </div>
          )}

          {/* STEP 5: RESULTS DASHBOARD */}
          {step === 5 && currentUpload && (
            <div className="space-y-6">
              {/* KPI cards */}
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
                <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                  <div className="text-xs font-medium text-slate-500">Total OD Records</div>
                  <div className="mt-1 text-2xl font-bold text-slate-900">{currentUpload.total_rows.toLocaleString()}</div>
                  <div className="mt-0.5 text-[11px] text-slate-500">
                    {currentUpload.unique_locations.toLocaleString()} unique locations ({currentUpload.cache_hits} cached)
                  </div>
                </div>
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 p-4 shadow-sm">
                  <div className="text-xs font-medium text-emerald-700">Successfully Mapped</div>
                  <div className="mt-1 text-2xl font-bold text-emerald-800">{currentUpload.mapped_records.toLocaleString()}</div>
                  <div className="mt-0.5 text-[11px] text-emerald-700">
                    {currentUpload.total_rows ? `${((currentUpload.mapped_records / currentUpload.total_rows) * 100).toFixed(1)}%` : "0%"}
                  </div>
                </div>
                <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 shadow-sm">
                  <div className="text-xs font-medium text-amber-700">Ambiguous / Partial</div>
                  <div className="mt-1 text-2xl font-bold text-amber-800">{currentUpload.ambiguous_records.toLocaleString()}</div>
                  <div className="mt-0.5 text-[11px] text-amber-700">Policy applied automatically</div>
                </div>
                <div className="rounded-xl border border-red-200 bg-red-50/60 p-4 shadow-sm">
                  <div className="text-xs font-medium text-red-700">Unmatched / Outside</div>
                  <div className="mt-1 text-2xl font-bold text-red-800">
                    {(currentUpload.unmatched_records + currentUpload.outside_records).toLocaleString()}
                  </div>
                  <div className="mt-0.5 text-[11px] text-red-700">
                    {currentUpload.outside_records} outside TAZ extent
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                  <div className="text-xs font-medium text-slate-500">Processing Time</div>
                  <div className="mt-1 text-2xl font-bold text-slate-900">
                    {currentUpload.processing_time_seconds?.toFixed(2) ?? "—"}s
                  </div>
                  <button
                    type="button"
                    onClick={() => setStep(6)}
                    className="mt-1 inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-600 hover:underline"
                  >
                    <Download className="h-3 w-3" /> Export Results
                  </button>
                </div>
              </div>

              {/* Method breakdown + Map */}
              <div className="grid gap-6 lg:grid-cols-3">
                <div className="lg:col-span-2">
                  <TAZMap geojson={tazGeoJson} points={mapPoints} />
                </div>
                <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <h3 className="text-sm font-semibold text-slate-900">Assignment Method Breakdown</h3>
                  <div className="mt-3 space-y-2">
                    {Object.entries(currentUpload.method_breakdown || {}).map(([method, count]) => (
                      <div key={method} className="flex items-center justify-between text-xs">
                        <span className="font-mono text-slate-600">{method}</span>
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 font-semibold text-slate-800">
                          {count}
                        </span>
                      </div>
                    ))}
                  </div>

                  <h3 className="mt-5 text-sm font-semibold text-slate-900">Confidence Tiers</h3>
                  <div className="mt-3 space-y-2">
                    {["high", "medium", "low", "none"].map((tier) => (
                      <div key={tier} className="flex items-center justify-between text-xs capitalize">
                        <span className="text-slate-600">{tier}</span>
                        <span className="font-semibold text-slate-800">
                          {currentUpload.confidence_breakdown?.[tier] ?? 0}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Results Table */}
              <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Mapped OD Records ({resultsCount})
                    </h3>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                      <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
                      <input
                        value={resultSearch}
                        onChange={(e) => setResultSearch(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && refreshResults()}
                        placeholder="Search location or TAZ..."
                        className="rounded-lg border border-slate-300 py-1.5 pl-8 pr-3 text-xs"
                      />
                    </div>
                    <select
                      value={resultFilter}
                      onChange={(e) => {
                        setResultFilter(e.target.value);
                        refreshResults(e.target.value, resultSearch);
                      }}
                      className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                    >
                      <option value="all">All Statuses</option>
                      <option value="mapped">Mapped</option>
                      <option value="ambiguous">Ambiguous</option>
                      <option value="partial">Partial</option>
                      <option value="outside_boundary">Outside Boundary</option>
                      <option value="unmatched">Unmatched</option>
                    </select>
                    <button
                      type="button"
                      onClick={() => refreshResults()}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      <RefreshCw className="h-3 w-3" /> Refresh
                    </button>
                  </div>
                </div>

                <div className="overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50">
                      <tr>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">#</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Origin Input</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Origin TAZ</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Destination Input</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Destination TAZ</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Method (O / D)</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Confidence</th>
                        <th className="px-3 py-2.5 text-left font-semibold text-slate-600">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {results.map((r) => (
                        <tr key={r.id} className="hover:bg-slate-50">
                          <td className="px-3 py-2.5 text-slate-500">{r.row_index}</td>
                          <td className="px-3 py-2.5 font-medium text-slate-800">{r.original_origin}</td>
                          <td className="px-3 py-2.5">
                            {r.origin_taz_id ? (
                              <div>
                                <span className="font-semibold text-indigo-700">{r.origin_taz_id}</span>{" "}
                                <span className="text-slate-600">{r.origin_taz_name}</span>
                              </div>
                            ) : (
                              <span className="text-slate-400">—</span>
                            )}
                          </td>
                          <td className="px-3 py-2.5 font-medium text-slate-800">{r.original_destination}</td>
                          <td className="px-3 py-2.5">
                            {r.destination_taz_id ? (
                              <div>
                                <span className="font-semibold text-indigo-700">{r.destination_taz_id}</span>{" "}
                                <span className="text-slate-600">{r.destination_taz_name}</span>
                              </div>
                            ) : (
                              <span className="text-slate-400">—</span>
                            )}
                          </td>
                          <td className="px-3 py-2.5 font-mono text-[11px] text-slate-500">
                            {r.origin_mapping_method} / {r.destination_mapping_method}
                          </td>
                          <td className="px-3 py-2.5 text-slate-700">
                            {(r.origin_confidence * 100).toFixed(0)}% / {(r.destination_confidence * 100).toFixed(0)}%
                          </td>
                          <td className="px-3 py-2.5">
                            <StatusBadge status={r.resolution_status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* STEP 6: EXPORT */}
          {step === 6 && currentUpload && (
            <div className="mx-auto max-w-2xl rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
              <div className="flex items-center gap-3">
                <CheckCircle2 className="h-8 w-8 text-emerald-600" />
                <div>
                  <h2 className="text-lg font-semibold text-slate-900">Export Enriched OD Dataset</h2>
                  <p className="text-xs text-slate-500">
                    Every original row and column from <strong>{currentUpload.filename}</strong> is preserved with 13 appended TAZ mapping columns.
                  </p>
                </div>
              </div>

              <div className="mt-6 grid gap-3">
                <a
                  href={api.exportUrl(currentUpload.id, "xlsx")}
                  className="flex items-center justify-between rounded-xl border border-indigo-200 bg-indigo-50 px-5 py-4 transition hover:bg-indigo-100"
                >
                  <div>
                    <div className="text-sm font-semibold text-indigo-900">Download Excel Workbook (.xlsx)</div>
                    <div className="text-xs text-indigo-700">
                      Includes <code>Mapped_OD</code> sheet + <code>Weighted_TAZ_Assignments</code> sheet
                    </div>
                  </div>
                  <Download className="h-5 w-5 text-indigo-700" />
                </a>

                <a
                  href={api.exportUrl(currentUpload.id, "csv")}
                  className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-5 py-4 transition hover:bg-slate-50"
                >
                  <div>
                    <div className="text-sm font-semibold text-slate-900">Download Enriched CSV (.csv)</div>
                    <div className="text-xs text-slate-500">Flat CSV with single TAZ assignment per Origin and Destination</div>
                  </div>
                  <Download className="h-5 w-5 text-slate-600" />
                </a>

                <a
                  href={api.exportUrl(currentUpload.id, "weighted_csv")}
                  className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-5 py-4 transition hover:bg-slate-50"
                >
                  <div>
                    <div className="text-sm font-semibold text-slate-900">Download Weighted Multi-TAZ CSV (.csv)</div>
                    <div className="text-xs text-slate-500">Proportional allocations for roads and localities spanning multiple TAZs</div>
                  </div>
                  <Download className="h-5 w-5 text-slate-600" />
                </a>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
