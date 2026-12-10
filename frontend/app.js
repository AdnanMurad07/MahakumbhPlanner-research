/* ── Utility ────────────────────────────────────────────────────────────────── */
const $ = (sel) => document.querySelector(sel);

/* ── Visualization constants ────────────────────────────────────────────────── */
const OVERLAP_THRESHOLD = 0.05; // 5% normalised overlap for disjointness badge

/* ── UI refs ─────────────────────────────────────────────────────────────────── */
const selParking = $('#selParking');
const selGhat = $('#selGhat');
const btnCalculate = $('#btnCalculate');
const btnSpinner = $('#btnSpinner');
const btnText = $('#btnText');
const statusEl = $('#status');

/* ── Location data (generic) ─────────────────────────────────────────────────── */

// Entry zones — crowd source nodes.
// These represent parking areas, road-entry checkpoints, or designated
// crowd staging areas surrounding the event venue.
const ENTRY_ZONES = [
  { id: 1, name: 'North Entry Zone — Zone A', lat: 23.18662280219278, lng: 75.75022205536028, cap: 1200 },
  { id: 2, name: 'North Entry Zone — Zone B', lat: 23.232057079346593, lng: 75.76730851018873, cap: 1200 },
  { id: 3, name: 'Northeast Entry Zone — Zone C', lat: 23.22802724315323, lng: 75.79587755778202, cap: 1200 },
  { id: 4, name: 'Northeast Entry Zone — Zone D', lat: 23.224811746893266, lng: 75.80087553553801, cap: 1200 },
  { id: 5, name: 'East Entry Zone — Zone E', lat: 23.19203815816575, lng: 75.8245316127179, cap: 1200 },
  { id: 6, name: 'Southeast Entry Zone — Zone F', lat: 23.098619233442268, lng: 75.87806165134069, cap: 1200 },
  { id: 7, name: 'Southeast Entry Zone — Zone G', lat: 23.123520506126106, lng: 75.8404864611556, cap: 1200 },
  { id: 8, name: 'South Entry Zone — Zone H', lat: 23.10653250781026, lng: 75.80640997383097, cap: 1200 },
  { id: 9, name: 'South Entry Zone — Zone I', lat: 23.11221426139876, lng: 75.80309493092503, cap: 1200 },
  { id: 10, name: 'Southwest Entry Zone — Zone J', lat: 23.134119519345294, lng: 75.7935105741665, cap: 1200 },
  { id: 11, name: 'Southwest Entry Zone — Zone K', lat: 23.127840766393867, lng: 75.78948836875064, cap: 1200 },
];

// Event gates — crowd destination / congregation nodes.
// These represent venue entry gates, river bank access points,
// or high-density congregation areas.
const EVENT_GATES = [
  { id: 1, name: 'Main Venue — Gate 1', lat: 23.186105503727106, lng: 75.76397381852391, cap: 2500 },
  { id: 2, name: 'Main Venue — Gate 2', lat: 23.186278918131723, lng: 75.76305292152048, cap: 2500 },
  { id: 3, name: 'Main Venue — Gate 3', lat: 23.184872410843035, lng: 75.76268435429387, cap: 2500 },
  { id: 4, name: 'Main Venue — Gate 4', lat: 23.183281363088337, lng: 75.76089186554412, cap: 2500 },
  { id: 5, name: 'Arena Gate — Gate 5', lat: 23.180564066697848, lng: 75.75738911228694, cap: 2500 },
  { id: 6, name: 'Arena Gate — Gate 6', lat: 23.186918020530708, lng: 75.76343255715332, cap: 2500 },
  { id: 7, name: 'Arena Gate — Gate 7', lat: 23.19013824612362, lng: 75.76373475950675, cap: 2500 },
];

/* ── Map init ────────────────────────────────────────────────────────────────── */
// Light-tile map consistent with the UI's light theme.
const TILE_URL = 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png';
const TILE_ATTRIB = '&copy; <a href="https://www.openstreetmap.org/copyright">OSM</a> &copy; <a href="https://carto.com/attributions">CARTO</a>';
const DEFAULT_CENTER = [23.1695, 75.7846];
const DEFAULT_ZOOM = 12;

const mapEntry = L.map('mapEntry', { zoomControl: true }).setView(DEFAULT_CENTER, DEFAULT_ZOOM);
const mapExit = L.map('mapExit', { zoomControl: true }).setView(DEFAULT_CENTER, DEFAULT_ZOOM);
const mapCombined = L.map('mapCombined', { zoomControl: true }).setView(DEFAULT_CENTER, DEFAULT_ZOOM);

L.tileLayer(TILE_URL, { attribution: TILE_ATTRIB, maxZoom: 19 }).addTo(mapEntry);
L.tileLayer(TILE_URL, { attribution: TILE_ATTRIB, maxZoom: 19 }).addTo(mapExit);
L.tileLayer(TILE_URL, { attribution: TILE_ATTRIB, maxZoom: 19 }).addTo(mapCombined);

// Compact legend overlay on combined map for screenshots / demos
const legendControl = L.control({ position: 'topright' });
legendControl.onAdd = function () {
  const div = L.DomUtil.create('div', 'map-legend-overlay');
  div.innerHTML = `
    <div class="map-legend-row">
      <span class="map-legend-swatch-dot" style="background:#22c55e; border:2px solid rgba(255,255,255,0.9);"></span>
      <span>Entry Zone (Source)</span>
    </div>
    <div class="map-legend-row">
      <span class="map-legend-swatch-dot" style="background:#ef4444; border:2px solid rgba(255,255,255,0.9);"></span>
      <span>Event Gate (Destination)</span>
    </div>
    <div class="map-legend-row">
      <span class="map-legend-swatch-line" style="background:#22c55e;"></span>
      <span>Entry Corridor</span>
    </div>
    <div class="map-legend-row">
      <span class="map-legend-swatch-line" style="background:#f97316;"></span>
      <span>Exit Corridor</span>
    </div>
  `;
  return div;
};
legendControl.addTo(mapCombined);

/* ── Layer state ────────────────────────────────────────────────────────────── */
let layersEntry = [];
let layersExit = [];
let layersCombined = [];
let markersEntry = [];
let markersExit = [];
let markersCombined = [];

/* ── Custom markers ─────────────────────────────────────────────────────────── */
function makeIcon(color, label = '') {
  return L.divIcon({
    className: '',
    html: `<div style="
        width:12px; height:12px;
        background:${color};
        border-radius:50%;
        border:2px solid rgba(255,255,255,0.8);
        box-shadow: 0 0 8px ${color}80;
      "></div>`,
    iconSize: [12, 12],
    iconAnchor: [6, 6],
  });
}

/* ── Dropdown population ────────────────────────────────────────────────────── */
function populateSelect(el, items, defaultLabel) {
  el.innerHTML =
    `<option value="">— ${defaultLabel} —</option>` +
    items.map((i) => `<option value="${i.id}">${i.name}</option>`).join('');
}

populateSelect(selParking, ENTRY_ZONES, 'Select entry zone');
populateSelect(selGhat, EVENT_GATES, 'Select event gate');

/* ── UI helpers ─────────────────────────────────────────────────────────────── */
function setStatus(msg, type = 'info') {
  statusEl.textContent = msg;
  statusEl.className = `status-bar show ${type}`;
}

function setLoading(on) {
  btnSpinner.style.display = on ? 'block' : 'none';
  btnText.textContent = on ? 'Optimizing routes…' : 'Compute Optimal Routes';
  btnCalculate.disabled = on;
  btnCalculate.classList.toggle('loading', on);
}

function clearMaps() {
  [...layersEntry, ...layersExit, ...layersCombined,
  ...markersEntry, ...markersExit, ...markersCombined].forEach((l) => l.remove());
  layersEntry = [];
  layersExit = [];
  layersCombined = [];
  markersEntry = [];
  markersExit = [];
  markersCombined = [];
}

/* ── Helpers ────────────────────────────────────────────────────────────────── */
function api(path, opts = {}) {
  const apiOrigin = window.location.port === '8000' ? window.location.origin : 'http://localhost:8000';
  return fetch(apiOrigin + path, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
}

function fmtDuration(s) { return Math.round(s / 60); }
function fmtDistance(m) { return (m / 1000).toFixed(1); }
function fmtOverlap(v) { return (v * 100).toFixed(2) + '%'; }

/* ── Metrics panel ──────────────────────────────────────────────────────────── */
function showMetrics(entryF, exitF, overlapScore) {
  if (!entryF || !exitF) return;

  const ep = entryF.properties;
  const xp = exitF.properties;

  $('#mEntryDur').textContent = fmtDuration(ep.duration_s);
  $('#mExitDur').textContent = fmtDuration(xp.duration_s);
  $('#mEntryDist').textContent = fmtDistance(ep.distance_m);
  $('#mExitDist').textContent = fmtDistance(xp.distance_m);

  const pct = overlapScore != null ? fmtOverlap(overlapScore) : 'N/A';
  $('#mOverlap').textContent = pct;

  $('#metricsPanel').style.display = 'block';

  // Overlap badge summarising disjointness constraint
  const badge = $('#overlapBadge');
  if (badge) {
    if (overlapScore == null) {
      badge.style.display = 'none';
      badge.className = 'overlap-badge';
    } else {
      const isGood = overlapScore < OVERLAP_THRESHOLD;
      badge.textContent = isGood
        ? 'Disjoint constraint satisfied'
        : 'Disjoint constraint violated';
      badge.className = 'overlap-badge ' + (isGood ? 'good' : 'warn');
      badge.style.display = 'inline-flex';
    }
  }

  // Overlap bar section
  const ol = $('#overlapSection');
  ol.style.display = 'block';

  const entryKm = ep.distance_m / 1000;
  const exitKm = xp.distance_m / 1000;
  const maxKm = Math.max(entryKm, exitKm, 0.01);
  const pctOv = Math.min(100, (overlapScore || 0) * 100);

  $('#barEntry').style.width = (entryKm / maxKm * 100).toFixed(1) + '%';
  $('#barExit').style.width = (exitKm / maxKm * 100).toFixed(1) + '%';
  $('#barOverlap').style.width = pctOv.toFixed(1) + '%';

  $('#barEntryPct').textContent = entryKm.toFixed(1) + ' km';
  $('#barExitPct').textContent = exitKm.toFixed(1) + ' km';
  $('#barOverlapPct').textContent = fmtOverlap(overlapScore || 0);
}

/* ── Draw markers ────────────────────────────────────────────────────────────── */
function drawMarkers(zone, gate) {
  const entryColor = '#22c55e';   // green for source
  const gateColor = '#ef4444';    // red for destination

  const popupZone = `<strong>${zone.name}</strong><br>Type: Entry Zone<br>Capacity: ${zone.cap}/hr`;
  const popupGate = `<strong>${gate.name}</strong><br>Type: Event Gate<br>Capacity: ${gate.cap}/hr`;

  const m1e = L.marker([zone.lat, zone.lng], { icon: makeIcon(entryColor) })
    .addTo(mapEntry).bindPopup(popupZone);
  const m2e = L.marker([gate.lat, gate.lng], { icon: makeIcon(gateColor) })
    .addTo(mapEntry).bindPopup(popupGate);

  const m1x = L.marker([zone.lat, zone.lng], { icon: makeIcon(entryColor) })
    .addTo(mapExit).bindPopup(popupZone);
  const m2x = L.marker([gate.lat, gate.lng], { icon: makeIcon(gateColor) })
    .addTo(mapExit).bindPopup(popupGate);

  const m1c = L.marker([zone.lat, zone.lng], { icon: makeIcon(entryColor) })
    .addTo(mapCombined).bindPopup(popupZone);
  const m2c = L.marker([gate.lat, gate.lng], { icon: makeIcon(gateColor) })
    .addTo(mapCombined).bindPopup(popupGate);

  const labelEntryOpts = {
    permanent: true,
    direction: 'top',
    offset: [0, -14],
    className: 'marker-label marker-label-entry',
  };
  const labelGateOpts = {
    permanent: true,
    direction: 'top',
    offset: [0, -14],
    className: 'marker-label marker-label-gate',
  };

  m1e.bindTooltip('Entry Zone (Source)', labelEntryOpts);
  m1x.bindTooltip('Entry Zone (Source)', labelEntryOpts);
  m1c.bindTooltip('Entry Zone (Source)', labelEntryOpts);

  m2e.bindTooltip('Event Gate (Destination)', labelGateOpts);
  m2x.bindTooltip('Event Gate (Destination)', labelGateOpts);
  m2c.bindTooltip('Event Gate (Destination)', labelGateOpts);

  markersEntry.push(m1e, m2e);
  markersExit.push(m1x, m2x);
  markersCombined.push(m1c, m2c);

  const bounds = L.latLngBounds([
    [zone.lat, zone.lng],
    [gate.lat, gate.lng],
  ]);
  mapEntry.fitBounds(bounds.pad(0.18));
  mapExit.fitBounds(bounds.pad(0.18));
  mapCombined.fitBounds(bounds.pad(0.18));
}

/* ── Render GeoJSON ──────────────────────────────────────────────────────────── */
function renderGeoJSON(geojson, overlapMetrics) {
  if (!geojson || !geojson.features) return;

  let bestEntry = null;
  let bestExit = null;

  // Identify best (minimum-duration) route per direction
  for (const f of geojson.features) {
    const dir = (f.properties?.direction || 'entry').toLowerCase();
    if (dir === 'entry') {
      if (!bestEntry || f.properties.duration_s < bestEntry.properties.duration_s)
        bestEntry = f;
    } else {
      if (!bestExit || f.properties.duration_s < bestExit.properties.duration_s)
        bestExit = f;
    }
  }

  const allPtsEntry = [];
  const allPtsExit = [];

  for (const f of geojson.features) {
    const coords = f.geometry.coordinates.map(([lng, lat]) => [lat, lng]);
    const dir = (f.properties?.direction || 'entry').toLowerCase();

    const isEntry = dir === 'entry';
    const isBest = f === bestEntry || f === bestExit;

    // Color scheme: green for entry, red/orange for exit; thicker, brighter when best
    const color = isEntry
      ? (isBest ? '#22c55e' : '#16a34a')
      : (isBest ? '#ef4444' : '#f97316');
    const weight = isBest ? 5.5 : 3.5;
    const opacity = isBest ? 0.95 : 0.75;

    const poly = L.polyline(coords, {
      color,
      weight,
      opacity,
      lineCap: 'round',
      lineJoin: 'round',
    });

    const dur = fmtDuration(f.properties.duration_s);
    const dist = fmtDistance(f.properties.distance_m);
    const ovl = (f.properties.overlap_score || 0).toFixed(3);

    poly.bindTooltip(
      `<b>${isEntry ? '↗ Entry' : '↙ Exit'} Corridor</b><br>` +
      `Duration: ${dur} min · Distance: ${dist} km<br>` +
      `Overlap score: ${ovl}`,
      { sticky: true }
    );

    poly.on('click', () => {
      const mid = coords[Math.floor(coords.length / 2)];
      (isEntry ? mapEntry : mapExit).flyTo(mid, 15, { duration: 0.5 });
    });

    if (isEntry) {
      poly.addTo(mapEntry);
      layersEntry.push(poly);
      coords.forEach((p) => allPtsEntry.push(p));
    } else {
      poly.addTo(mapExit);
      layersExit.push(poly);
      coords.forEach((p) => allPtsExit.push(p));
    }
  }

  // Fit map bounds
  if (allPtsEntry.length) mapEntry.fitBounds(L.latLngBounds(allPtsEntry).pad(0.12));
  if (allPtsExit.length) mapExit.fitBounds(L.latLngBounds(allPtsExit).pad(0.12));

  // Map card glow
  const cardEntry = $('#cardEntry');
  const cardExit = $('#cardExit');
  const cardComb = $('#cardCombined');
  if (cardEntry) cardEntry.classList.add('active-entry');
  if (cardExit) cardExit.classList.add('active-exit');
  if (cardComb) cardComb.classList.add('active-combined');

  // Bottom stats — individual maps
  if (bestEntry) {
    const s = $('#entryStats');
    if (s) s.classList.add('show');
    $('#entryDuration').textContent = fmtDuration(bestEntry.properties.duration_s);
    $('#entryDistance').textContent = fmtDistance(bestEntry.properties.distance_m);
  }

  if (bestExit) {
    const s = $('#exitStats');
    if (s) s.classList.add('show');
    $('#exitDuration').textContent = fmtDuration(bestExit.properties.duration_s);
    $('#exitDistance').textContent = fmtDistance(bestExit.properties.distance_m);
  }

  /* ── Combined map: draw all features with per-direction colour scheme ────── */
  const allPtsCombined = [];

  for (const f of geojson.features) {
    const coords = f.geometry.coordinates.map(([lng, lat]) => [lat, lng]);
    const dir = (f.properties?.direction || 'entry').toLowerCase();
    const isEntry = dir === 'entry';
    const isBest = f === bestEntry || f === bestExit;

    // Entry = green family, Exit = red/orange family; best = saturated + thicker
    const color = isEntry
      ? (isBest ? '#22c55e' : '#16a34a')
      : (isBest ? '#ef4444' : '#f97316');
    const weight = isBest ? 5.5 : 3.5;
    const opacity = isBest ? 0.96 : 0.78;

    const polyC = L.polyline(coords, {
      color,
      weight,
      opacity,
      lineCap: 'round',
      lineJoin: 'round',
    });

    const dur = fmtDuration(f.properties.duration_s);
    const dist = fmtDistance(f.properties.distance_m);
    const ovl = (f.properties.overlap_score || 0).toFixed(3);
    polyC.bindTooltip(
      `<b>${isEntry ? '↗ Entry' : '↙ Exit'} Corridor</b><br>` +
      `Duration: ${dur} min · Distance: ${dist} km<br>` +
      `Overlap score: ${ovl}`,
      { sticky: true },
    );
    polyC.on('click', () => mapCombined.flyTo(coords[Math.floor(coords.length / 2)], 15, { duration: 0.5 }));

    polyC.addTo(mapCombined);
    layersCombined.push(polyC);
    coords.forEach((p) => allPtsCombined.push(p));
  }

  if (allPtsCombined.length) mapCombined.fitBounds(L.latLngBounds(allPtsCombined).pad(0.12));

  // Combined stats strip
  if (bestEntry && bestExit) {
    const cs = $('#combinedStats');
    if (cs) cs.classList.add('show');
    $('#combinedEntryDur').textContent = fmtDuration(bestEntry.properties.duration_s);
    $('#combinedEntryDist').textContent = fmtDistance(bestEntry.properties.distance_m);
    $('#combinedExitDur').textContent = fmtDuration(bestExit.properties.duration_s);
    $('#combinedExitDist').textContent = fmtDistance(bestExit.properties.distance_m);
    const ol = overlapMetrics?.entry_exit_overlap ?? overlapMetrics?.normalized_overlap;
    $('#combinedOverlap').textContent = ol != null ? fmtOverlap(ol) : 'N/A';
  }

  // Sidebar metrics
  const overlap = overlapMetrics?.entry_exit_overlap ?? overlapMetrics?.normalized_overlap ?? null;
  showMetrics(bestEntry, bestExit, overlap);
}

/* ── Main handler ────────────────────────────────────────────────────────────── */
btnCalculate.addEventListener('click', async () => {
  const pid = Number(selParking.value);
  const gid = Number(selGhat.value);

  if (!pid || !gid) {
    setStatus('Please select both an Entry Zone and an Event Gate.', 'error');
    return;
  }

  const zone = ENTRY_ZONES.find((z) => z.id === pid);
  const gate = EVENT_GATES.find((g) => g.id === gid);

  if (!zone || !gate) {
    setStatus('Invalid selection — please try again.', 'error');
    return;
  }

  // Reset state
  clearMaps();
  $('#cardEntry').classList.remove('active-entry');
  $('#cardExit').classList.remove('active-exit');
  $('#cardCombined').classList.remove('active-combined');
  $('#entryStats').classList.remove('show');
  $('#exitStats').classList.remove('show');
  $('#combinedStats').classList.remove('show');
  $('#metricsPanel').style.display = 'none';
  $('#overlapSection').style.display = 'none';

  setLoading(true);
  setStatus('Querying Google Directions & running ILP solver…', 'info');

  // Place markers immediately for visual feedback
  drawMarkers(zone, gate);

  try {
    const res = await api('/generate_combined_routes', {
      method: 'POST',
      body: JSON.stringify({
        parking_id: pid,
        ghat_id: gid,
        mode: 'driving',
      }),
    });

    const data = await res.json();
    if (!res.ok) throw new Error(data?.detail || JSON.stringify(data));

    renderGeoJSON(data.geojson || null, data.overlap_metrics || null);

    const om = data.overlap_metrics || {};
    const ovl = om.entry_exit_overlap ?? om.normalized_overlap;
    const ovlS = ovl != null ? fmtOverlap(ovl) : 'N/A';

    setStatus(
      `✓ Optimization complete — ${data.entry_routes} entry route, ${data.exit_routes} exit route. ` +
      `Corridor overlap: ${ovlS}`,
      'success',
    );
  } catch (err) {
    setStatus(`Error: ${err.message}`, 'error');
    console.error('[CrowdRoute] Route calculation failed:', err);
  } finally {
    setLoading(false);
  }
});

/* ── Init ────────────────────────────────────────────────────────────────────── */
setStatus('Select an entry zone and event gate to begin route optimization.', 'info');

// Academic screenshot light theme toggle
const themeToggle = document.getElementById('themeToggle');
if (themeToggle) {
  themeToggle.addEventListener('click', () => {
    const body = document.body;
    const isLight = body.classList.toggle('light-theme');
    themeToggle.textContent = isLight ? 'Screenshot Dark Theme' : 'Screenshot Light Theme';
  });
}
