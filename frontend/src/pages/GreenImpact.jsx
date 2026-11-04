import React, { useCallback, useEffect, useMemo, useState } from "react";
import axios from "axios";
import {
  MapContainer,
  Polyline,
  Popup,
  TileLayer,
  useMap,
} from "react-leaflet";
import "leaflet/dist/leaflet.css";
import { AlertTriangle, RefreshCw, X } from "lucide-react";
import { API_BASE_URL } from "../apiConfig";
import { useAuth } from "../context/AuthContext";
import { useLocation } from "../hooks/useLocation";
import "../styles/GreenImpact.css";

const decodePolyline = (encoded, precision = 5) => {
  if (typeof encoded !== "string" || !encoded) throw new Error("Invalid corridor geometry");
  const factor = 10 ** precision;
  let index = 0;
  let latitude = 0;
  let longitude = 0;
  const coordinates = [];

  while (index < encoded.length) {
    const values = [];
    for (let coordinate = 0; coordinate < 2; coordinate += 1) {
      let result = 0;
      let shift = 0;
      let byte;
      do {
        if (index >= encoded.length) throw new Error("Truncated corridor geometry");
        byte = encoded.charCodeAt(index) - 63;
        index += 1;
        result |= (byte & 0x1f) << shift;
        shift += 5;
      } while (byte >= 0x20);
      values.push(result & 1 ? ~(result >> 1) : result >> 1);
    }
    latitude += values[0];
    longitude += values[1];
    coordinates.push([longitude / factor, latitude / factor]);
  }
  return coordinates;
};

const corridorCoordinates = (corridor) => {
  const geometry = corridor?.geometry;
  if (!geometry || geometry.type !== "LineString") return [];
  if (geometry.encoding === "google_encoded_polyline") {
    return decodePolyline(geometry.coordinates, geometry.precision);
  }
  return Array.isArray(geometry.coordinates) ? geometry.coordinates : [];
};

const isValidCoordinate = (coordinate) => (
  Array.isArray(coordinate)
  && coordinate.length >= 2
  && Number.isFinite(coordinate[0])
  && Number.isFinite(coordinate[1])
  && coordinate[0] >= -180
  && coordinate[0] <= 180
  && coordinate[1] >= -90
  && coordinate[1] <= 90
);

const hasReviewerClaim = (token) => {
  if (typeof token !== "string") return false;
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return payload.admin === true || ["admin", "reviewer", "superadmin"].includes(payload.role);
  } catch {
    return false;
  }
};

const CorridorViewport = ({ corridors }) => {
  const map = useMap();
  useEffect(() => {
    const coordinates = corridors.flatMap((corridor) => corridor.coordinates || [])
      .filter(isValidCoordinate)
      .map(([longitude, latitude]) => [latitude, longitude]);
    if (coordinates.length > 1) map.fitBounds(coordinates, { padding: [30, 30], maxZoom: 15 });
  }, [corridors, map]);
  return null;
};

const GreenImpact = () => {
  const { idToken } = useAuth();
  const { location } = useLocation();
  const [corridors, setCorridors] = useState([]);
  const [plantationPlans, setPlantationPlans] = useState([]);
  const [reviewerAllowed, setReviewerAllowed] = useState(null);
  const [planForm, setPlanForm] = useState({
    species: "",
    provisionalQuantity: "",
    siteSuitabilityNotes: "",
    planStatus: "proposed",
    corridorId: "",
  });
  const [planError, setPlanError] = useState("");
  const [planSaving, setPlanSaving] = useState(false);
  const [selected, setSelected] = useState(null);
  const [sourceFilter, setSourceFilter] = useState("all");
  const [evidenceFilter, setEvidenceFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [lastUpdatedAt, setLastUpdatedAt] = useState(null);
  const [guidance, setGuidance] = useState("");
  const [guidanceLoading, setGuidanceLoading] = useState(false);
  const [guidanceError, setGuidanceError] = useState("");

  const fetchCorridors = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({
        lat: String(location.lat),
        lon: String(location.lon),
      });
      const response = await axios.get(`${API_BASE_URL}/api/green-impact/corridors?${params}`);
      const records = (response.data.corridors || []).map((corridor) => ({
        ...corridor,
        coordinates: corridorCoordinates(corridor),
      })).filter((corridor) => corridor.coordinates.length > 1 && corridor.coordinates.every(isValidCoordinate));
      setCorridors(records);
      setStale(Boolean(response.data.stale));
      setLastUpdatedAt(response.data.lastUpdatedAt || null);
      setSelected((current) => current && records.find((item) => item.segmentId === current.segmentId) || null);
    } catch (requestError) {
      console.error("Green Impact corridor fetch failed:", requestError);
      setError(requestError.response?.data?.message || "Green Impact data is unavailable.");
    } finally {
      setLoading(false);
    }
  }, [location.lat, location.lon]);

  useEffect(() => {
    fetchCorridors();
  }, [fetchCorridors]);

  const requestGuidance = async (corridor) => {
    setSelected(corridor);
    setGuidance("");
    setGuidanceError("");
    setGuidanceLoading(true);
    try {
      const response = await axios.post(`${API_BASE_URL}/api/green-impact/plantation-guidance`, {
        city: location.city,
        corridor: {
          segmentId: corridor.segmentId,
          meanExposureScore: corridor.meanExposureScore,
          observationCount: corridor.observationCount,
          evidenceStatus: corridor.evidenceStatus,
          sourceType: corridor.sourceType,
          firstObservedAt: corridor.firstObservedAt,
          lastObservedAt: corridor.lastObservedAt,
        },
      });
      setGuidance(response.data.guidance || "");
    } catch (requestError) {
      setGuidanceError(requestError.response?.data?.message || "AI guidance is unavailable.");
    } finally {
      setGuidanceLoading(false);
    }
  };

  useEffect(() => {
    if (!idToken || !hasReviewerClaim(idToken)) {
      setReviewerAllowed(false);
      return;
    }

    axios.get(`${API_BASE_URL}/api/green-impact/plantation-plans`, {
      headers: { Authorization: `Bearer ${idToken}` },
    }).then((response) => {
      setReviewerAllowed(true);
      setPlantationPlans(response.data.plans || []);
    }).catch((requestError) => {
      if (requestError.response?.status !== 403) {
        console.error("Plantation plan fetch failed:", requestError);
      }
      setReviewerAllowed(false);
    });
  }, [idToken]);

  const savePlantationPlan = async (event) => {
    event.preventDefault();
    setPlanSaving(true);
    setPlanError("");
    try {
      const response = await axios.post(
        `${API_BASE_URL}/api/green-impact/plantation-plans`,
        {
          ...planForm,
          provisionalQuantity: planForm.provisionalQuantity === ""
            ? null
            : Number(planForm.provisionalQuantity),
          corridorId: planForm.corridorId || null,
        },
        { headers: { Authorization: `Bearer ${idToken}` } },
      );
      setPlantationPlans((plans) => [response.data.plan, ...plans]);
      setPlanForm({
        species: "",
        provisionalQuantity: "",
        siteSuitabilityNotes: "",
        planStatus: "proposed",
        corridorId: "",
      });
    } catch (requestError) {
      setPlanError(requestError.response?.data?.message || "Could not save plantation plan.");
    } finally {
      setPlanSaving(false);
    }
  };

  const filteredCorridors = useMemo(() => corridors
    .filter((corridor) => (
      (sourceFilter === "all" || corridor.sourceType === sourceFilter)
      && (evidenceFilter === "all" || corridor.evidenceStatus === evidenceFilter)
    ))
    .sort((first, second) => (
      Number(second.meanExposureScore || 0) - Number(first.meanExposureScore || 0)
    )), [corridors, sourceFilter, evidenceFilter]);

  const mapCenter = filteredCorridors[0]?.coordinates?.[0]
    ? [filteredCorridors[0].coordinates[0][1], filteredCorridors[0].coordinates[0][0]]
    : [20.9343, 77.7489];

  return (
    <div className="green-impact-page">
      <header className="green-impact-header">
        <div>
          <p className="green-impact-kicker">GREEN IMPACT</p>
          <h1>Modelled exposure corridors</h1>
          <p className="green-impact-description">
            Repeated route-derived candidates. These are modelled exposure values, not measured AQI or PM readings.
          </p>
        </div>
        <button type="button" className="green-impact-refresh" onClick={fetchCorridors} disabled={loading}>
          <RefreshCw size={16} className={loading ? "green-impact-spin" : ""} /> Refresh
        </button>
      </header>

      {stale && (
        <div className="green-impact-banner warning">
          <AlertTriangle size={17} /> Data may be stale. Last update: {lastUpdatedAt ? new Date(lastUpdatedAt).toLocaleString() : "unknown"}.
        </div>
      )}

      <div className="green-impact-filters card">
        <label>
          Source type
          <select value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value)}>
            <option value="all">All sources</option>
            <option value="modelled_route_exposure">Modelled route exposure</option>
            <option value="sensor_observation">Sensor observation</option>
          </select>
        </label>
        <label>
          Evidence status
          <select value={evidenceFilter} onChange={(event) => setEvidenceFilter(event.target.value)}>
            <option value="all">All evidence</option>
            <option value="insufficient_evidence">Insufficient evidence</option>
            <option value="repeated_candidate">Repeated candidate</option>
          </select>
        </label>
      </div>

      {error && (
        <div className="green-impact-state card error">
          <AlertTriangle size={20} />
          <p>{error}</p>
          <button type="button" className="btn-primary" onClick={fetchCorridors}>Retry</button>
        </div>
      )}

      {loading && !error && <div className="green-impact-state card">Loading Green Impact corridors...</div>}

      {!loading && !error && corridors.length === 0 && (
        <div className="green-impact-state card">
          <h2>No aggregated corridors yet</h2>
          <p>Successful route observations will appear here after aggregation reaches the prototype evidence threshold.</p>
        </div>
      )}

      {!loading && !error && corridors.length > 0 && filteredCorridors.length === 0 && (
        <div className="green-impact-state card">No corridors match the selected filters.</div>
      )}

      {!loading && !error && filteredCorridors.length > 0 && (
        <div className="green-impact-grid">
          <div className="green-impact-map card">
            <MapContainer center={mapCenter} zoom={12} scrollWheelZoom style={{ height: "100%", minHeight: 420 }}>
              <TileLayer
                url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
                attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              />
              <CorridorViewport corridors={filteredCorridors} />
              {filteredCorridors.map((corridor) => (
                <Polyline
                  key={corridor.segmentId}
                  positions={corridor.coordinates.map(([longitude, latitude]) => [latitude, longitude])}
                  color={corridor.evidenceStatus === "repeated_candidate" ? "#ff8c42" : "#00e5a0"}
                  weight={selected?.segmentId === corridor.segmentId ? 8 : 5}
                  opacity={selected?.segmentId === corridor.segmentId ? 1 : 0.7}
                  eventHandlers={{ click: () => requestGuidance(corridor) }}
                >
                  <Popup>
                    <strong>MODELLED ROUTE EXPOSURE</strong><br />
                    Mean score: {Number(corridor.meanExposureScore).toFixed(1)}<br />
                    Observations: {corridor.observationCount}
                  </Popup>
                </Polyline>
              ))}
            </MapContainer>
          </div>

          <div className="green-impact-list">
            {filteredCorridors.map((corridor) => (
              <button
                type="button"
                key={corridor.segmentId}
                className={`green-impact-corridor card${selected?.segmentId === corridor.segmentId ? " selected" : ""}`}
                onClick={() => requestGuidance(corridor)}
              >
                <span className="green-impact-corridor-status">{corridor.evidenceStatus}</span>
                <strong>Modelled route exposure</strong>
                <span>Mean exposure score: {Number(corridor.meanExposureScore).toFixed(1)}</span>
                <span>Observations: {corridor.observationCount}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {selected && (
        <section className="green-impact-details card">
          <button type="button" className="green-impact-close" onClick={() => setSelected(null)} aria-label="Close corridor details"><X size={17} /></button>
          <p className="green-impact-kicker">SELECTED CORRIDOR</p>
          <h2>Modelled route exposure</h2>
          <div className="green-impact-detail-grid">
            <span>Mean exposure score<strong>{Number(selected.meanExposureScore).toFixed(1)}</strong></span>
            <span>Observation count<strong>{selected.observationCount}</strong></span>
            <span>Source type<strong>{selected.sourceType}</strong></span>
            <span>Evidence status<strong>{selected.evidenceStatus}</strong></span>
            <span>Date range<strong>{selected.firstObservedAt && selected.lastObservedAt ? `${new Date(selected.firstObservedAt).toLocaleDateString()} – ${new Date(selected.lastObservedAt).toLocaleDateString()}` : "Not available"}</strong></span>
            <span>Review status<strong>Not available</strong></span>
          </div>
          <p className="green-impact-note">Review status is not currently provided by the backend. Modelled exposure is not sensor measurement.</p>
          <div className="green-impact-guidance">
            <p className="green-impact-kicker">AI PLANTING GUIDANCE</p>
            {guidanceLoading && <p>Generating preliminary guidance...</p>}
            {guidanceError && <p className="green-impact-form-error">{guidanceError}</p>}
            {guidance && <p className="green-impact-guidance-text">{guidance}</p>}
            {!guidanceLoading && !guidanceError && !guidance && <p>Click a corridor to request preliminary guidance.</p>}
            <small>Recommendations require local forestry, horticulture, and municipal review. They do not prove pollution reduction.</small>
          </div>
        </section>
      )}

      {reviewerAllowed && (
        <section className="green-impact-details card">
          <p className="green-impact-kicker">REVIEWER PLANNING</p>
          <h2>Preliminary plantation plan</h2>
          <p className="green-impact-note">
            These suggestions require local expert review. Exposure does not establish soil, water, permission, utilities, safety, or site suitability.
          </p>
          <form className="green-impact-plan-form" onSubmit={savePlantationPlan}>
            <label>
              Proposed species
              <input value={planForm.species} onChange={(event) => setPlanForm({ ...planForm, species: event.target.value })} required maxLength={120} />
            </label>
            <label>
              Provisional quantity
              <input type="number" min="0" step="1" value={planForm.provisionalQuantity} onChange={(event) => setPlanForm({ ...planForm, provisionalQuantity: event.target.value })} />
            </label>
            <label>
              Plan status
              <input value={planForm.planStatus} onChange={(event) => setPlanForm({ ...planForm, planStatus: event.target.value })} required maxLength={40} />
            </label>
            <label>
              Corridor ID (optional)
              <input value={planForm.corridorId} onChange={(event) => setPlanForm({ ...planForm, corridorId: event.target.value })} maxLength={160} />
            </label>
            <label className="green-impact-plan-wide">
              Site suitability notes
              <textarea value={planForm.siteSuitabilityNotes} onChange={(event) => setPlanForm({ ...planForm, siteSuitabilityNotes: event.target.value })} maxLength={2000} rows={4} />
            </label>
            {planError && <p className="green-impact-form-error">{planError}</p>}
            <button type="submit" className="btn-primary" disabled={planSaving}>
              {planSaving ? "Saving..." : "Record preliminary plan"}
            </button>
          </form>
          {plantationPlans.length > 0 && (
            <div className="green-impact-plan-list">
              {plantationPlans.map((plan) => (
                <div className="green-impact-plan-item" key={plan.id || `${plan.createdAt}-${plan.species}`}>
                  <strong>{plan.species}</strong>
                  <span>{plan.planStatus} · {plan.provisionalQuantity ?? "Quantity not provided"}</span>
                  <small>{plan.siteSuitabilityNotes || "No suitability notes recorded."}</small>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
};

export default GreenImpact;
