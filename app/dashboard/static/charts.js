/**
 * Reusable Chart.js and Leaflet rendering helpers with PNG export and
 * optional Okabe-Ito colorblind-safe palette.
 */
const registry = new Map();
let leafletMap = null;

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function getPalette(_colorblind) {
  return {
    sky: cssVar("--sky") || "#38bdf8",
    emerald: cssVar("--emerald") || "#f59e0b",
    amber: cssVar("--amber") || "#fde047",
    coral: cssVar("--coral") || "#fb7185",
    violet: cssVar("--violet") || "#a78bfa",
    orange: cssVar("--orange") || "#fb923c",
  };
}

function destroyChart(id) {
  if (registry.has(id)) {
    registry.get(id).destroy();
    registry.delete(id);
  }
}

export function exportChartPng(canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const link = document.createElement("a");
  link.download = `vayufit_${canvasId}.png`;
  link.href = canvas.toDataURL("image/png");
  link.click();
}

export function renderSparkline(canvasId, values, color) {
  destroyChart(canvasId);
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart) return;
  const chart = new Chart(el, {
    type: "line",
    data: {
      labels: values.map((_, i) => i + 1),
      datasets: [{
        data: values,
        borderColor: color,
        backgroundColor: `${color}28`,
        borderWidth: 2,
        fill: true,
        tension: 0.35,
        pointRadius: 0,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 400 },
      plugins: { legend: { display: false }, tooltip: { enabled: false } },
      scales: { x: { display: false }, y: { display: false } },
    },
  });
  registry.set(canvasId, chart);
}

export function renderVolumeChart(weekly, metric, unit, colorblind) {
  destroyChart("chart-volume");
  const el = document.getElementById("chart-volume");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);
  const text = cssVar("--text");
  const muted = cssVar("--muted");
  const grid = cssVar("--border");

  const mult = metric === "distance_km" && unit === "mi" ? 0.621371 : (metric === "elevation_m" && unit === "mi" ? 3.28084 : 1);
  const label = metric === "distance_km" ? `Distance (${unit})` : (metric === "time_min" ? "Time (min)" : `Elevation (${unit === "mi" ? "ft" : "m"})`);
  const color = metric === "distance_km" ? pal.emerald : (metric === "time_min" ? pal.sky : pal.amber);

  const chart = new Chart(el, {
    type: "bar",
    data: {
      labels: weekly.map((w) => w.week.slice(5)),
      datasets: [{
        label,
        data: weekly.map((w) => Number((w[metric] * mult).toFixed(1))),
        backgroundColor: color,
        borderRadius: 6,
        maxBarThickness: 38,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: cssVar("--panel-elev"),
          titleColor: text,
          bodyColor: text,
          borderColor: grid,
          borderWidth: 1,
        },
      },
      scales: {
        x: { ticks: { color: muted }, grid: { display: false } },
        y: { ticks: { color: muted }, grid: { color: grid }, beginAtZero: true },
      },
    },
  });
  registry.set("chart-volume", chart);
}

export function renderPaceHrChart(points, unit, colorblind) {
  destroyChart("chart-pace-hr");
  const el = document.getElementById("chart-pace-hr");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);
  const muted = cssVar("--muted");
  const grid = cssVar("--border");
  const paceDiv = unit === "mi" ? 0.621371 * 60 : 60;

  const chart = new Chart(el, {
    type: "line",
    data: {
      labels: points.map((p) => p.date.slice(5)),
      datasets: [
        {
          label: `Pace (min/${unit})`,
          data: points.map((p) => Number((p.pace_s_per_km / paceDiv).toFixed(2))),
          borderColor: pal.sky,
          backgroundColor: `${pal.sky}22`,
          yAxisID: "yPace",
          tension: 0.3,
          pointRadius: 2.5,
        },
        {
          label: "Avg HR (bpm)",
          data: points.map((p) => p.avg_hr),
          borderColor: pal.coral,
          yAxisID: "yHr",
          tension: 0.3,
          pointRadius: 2.5,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: cssVar("--text"), usePointStyle: true } },
        zoom: {
          zoom: { wheel: { enabled: true }, pinch: { enabled: true }, drag: { enabled: true }, mode: "x" },
          pan: { enabled: true, mode: "x" },
        },
      },
      scales: {
        x: { ticks: { color: muted, maxTicksLimit: 10 }, grid: { display: false } },
        yPace: {
          position: "left",
          reverse: true,
          ticks: { color: pal.sky },
          grid: { color: grid },
        },
        yHr: {
          position: "right",
          ticks: { color: pal.coral },
          grid: { display: false },
        },
      },
    },
  });
  registry.set("chart-pace-hr", chart);
}

export function resetPaceHrZoom() {
  const chart = registry.get("chart-pace-hr");
  if (chart && typeof chart.resetZoom === "function") chart.resetZoom();
}

export function renderLoadChart(points, colorblind) {
  destroyChart("chart-load");
  const el = document.getElementById("chart-load");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);
  const muted = cssVar("--muted");
  const grid = cssVar("--border");

  const chart = new Chart(el, {
    type: "line",
    data: {
      labels: points.map((p) => p.date.slice(5)),
      datasets: [
        { label: "Fitness (CTL)", data: points.map((p) => p.ctl), borderColor: pal.sky, borderWidth: 2.3, pointRadius: 0, tension: 0.3 },
        { label: "Fatigue (ATL)", data: points.map((p) => p.atl), borderColor: pal.orange, borderWidth: 2.0, borderDash: [4, 3], pointRadius: 0, tension: 0.3 },
        { label: "Form (TSB)", data: points.map((p) => p.tsb), borderColor: pal.emerald, backgroundColor: `${pal.emerald}22`, fill: true, borderWidth: 1.8, pointRadius: 0, tension: 0.3 },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: cssVar("--text"), usePointStyle: true } } },
      scales: {
        x: { ticks: { color: muted, maxTicksLimit: 10 }, grid: { display: false } },
        y: { ticks: { color: muted }, grid: { color: grid } },
      },
    },
  });
  registry.set("chart-load", chart);
}

export function renderZonesDonut(zones, colorblind) {
  destroyChart("chart-zones");
  const el = document.getElementById("chart-zones");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);
  const colors = [pal.sky, pal.emerald, pal.amber, pal.orange, pal.coral];

  const chart = new Chart(el, {
    type: "doughnut",
    data: {
      labels: zones.map((z) => z.zone),
      datasets: [{
        data: zones.map((z) => z.minutes),
        backgroundColor: colors,
        borderColor: cssVar("--panel"),
        borderWidth: 3,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "66%",
      plugins: {
        legend: { position: "bottom", labels: { color: cssVar("--text"), boxWidth: 12, padding: 10 } },
      },
    },
  });
  registry.set("chart-zones", chart);
}

export function renderDetailStreamChart(stream, unit, colorblind) {
  destroyChart("chart-detail-stream");
  const el = document.getElementById("chart-detail-stream");
  if (!el || !window.Chart || !stream) return;
  const pal = getPalette(colorblind);
  const mult = unit === "mi" ? 0.621371 : 1;

  const chart = new Chart(el, {
    type: "line",
    data: {
      labels: stream.distance_km.map((d) => `${(d * mult).toFixed(1)}`),
      datasets: [
        { label: "Elevation (m)", data: stream.elevation_m, borderColor: pal.violet, backgroundColor: `${pal.violet}28`, fill: true, yAxisID: "yElev", pointRadius: 0, tension: 0.3 },
        { label: "HR (bpm)", data: stream.heartrate, borderColor: pal.coral, yAxisID: "yHr", pointRadius: 0, tension: 0.3 },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: cssVar("--text"), boxWidth: 10 } } },
      scales: {
        x: { ticks: { color: cssVar("--muted"), maxTicksLimit: 8 }, grid: { display: false } },
        yElev: { position: "left", ticks: { color: pal.violet }, grid: { color: cssVar("--border") } },
        yHr: { position: "right", ticks: { color: pal.coral }, grid: { display: false } },
      },
    },
  });
  registry.set("chart-detail-stream", chart);
}

export function renderRouteMap(coords) {
  const container = document.getElementById("drawer-map");
  const empty = document.getElementById("drawer-map-empty");
  if (!container || !empty) return;

  if (leafletMap) {
    leafletMap.remove();
    leafletMap = null;
  }
  if (!coords || coords.length < 2 || !window.L) {
    container.classList.add("hidden");
    empty.classList.remove("hidden");
    return;
  }
  container.classList.remove("hidden");
  empty.classList.add("hidden");

  leafletMap = L.map(container, { scrollWheelZoom: false });
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap",
    maxZoom: 18,
  }).addTo(leafletMap);
  const polyline = L.polyline(coords, { color: "#38BDF8", weight: 4 }).addTo(leafletMap);
  L.circleMarker(coords[0], { radius: 6, color: "#34D399", fillOpacity: 1 }).addTo(leafletMap);
  leafletMap.fitBounds(polyline.getBounds(), { padding: [22, 22] });
  setTimeout(() => leafletMap && leafletMap.invalidateSize(), 260);
}

export function renderMuscleChart(muscleVolumes, colorblind) {
  destroyChart("chart-muscles");
  const el = document.getElementById("chart-muscles");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);
  const colors = [pal.sky, pal.emerald, pal.amber, pal.violet, pal.orange, pal.coral];

  const chart = new Chart(el, {
    type: "bar",
    data: {
      labels: muscleVolumes.map((m) => m.muscle_group.charAt(0).toUpperCase() + m.muscle_group.slice(1)),
      datasets: [{
        label: "Volume (kg)",
        data: muscleVolumes.map((m) => m.volume_kg),
        backgroundColor: muscleVolumes.map((_, i) => colors[i % colors.length]),
        borderRadius: 6,
      }],
    },
    options: {
      indexAxis: "y",
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border") }, beginAtZero: true },
        y: { ticks: { color: cssVar("--text") }, grid: { display: false } },
      },
    },
  });
  registry.set("chart-muscles", chart);
}

export function renderE1rmChart(exerciseName, points, colorblind) {
  destroyChart("chart-e1rm");
  const el = document.getElementById("chart-e1rm");
  if (!el || !window.Chart) return;
  const pal = getPalette(colorblind);

  const chart = new Chart(el, {
    type: "line",
    data: {
      labels: points.map((p) => p.date.slice(5)),
      datasets: [{
        label: `${exerciseName} e1RM (kg)`,
        data: points.map((p) => p.e1rm_kg),
        borderColor: pal.emerald,
        backgroundColor: `${pal.emerald}26`,
        fill: true,
        tension: 0.3,
        pointRadius: 3.5,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { labels: { color: cssVar("--text") } } },
      scales: {
        x: { ticks: { color: cssVar("--muted"), maxTicksLimit: 10 }, grid: { display: false } },
        y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border") } },
      },
    },
  });
  registry.set("chart-e1rm", chart);
}

export function renderInlineChatChart(canvasId, spec, colorblind) {
  destroyChart(canvasId);
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart || !spec) return;
  const pal = getPalette(colorblind);
  const colors = [pal.sky, pal.emerald, pal.amber, pal.orange, pal.coral, pal.violet];

  let config;
  if (spec.type === "doughnut") {
    config = {
      type: "doughnut",
      data: {
        labels: spec.labels,
        datasets: [{ data: spec.values, backgroundColor: colors, borderColor: cssVar("--panel"), borderWidth: 2 }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "60%",
        plugins: { legend: { position: "right", labels: { color: cssVar("--text"), boxWidth: 10, font: { size: 10 } } } },
      },
    };
  } else if (spec.type === "load") {
    config = {
      type: "line",
      data: {
        labels: spec.labels,
        datasets: [
          { label: "CTL", data: spec.ctl, borderColor: pal.sky, borderWidth: 2, pointRadius: 0 },
          { label: "ATL", data: spec.atl, borderColor: pal.orange, borderWidth: 1.8, borderDash: [3, 3], pointRadius: 0 },
          { label: "TSB", data: spec.tsb, borderColor: pal.emerald, borderWidth: 1.6, pointRadius: 0 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { labels: { color: cssVar("--text"), boxWidth: 10, font: { size: 10 } } } },
        scales: {
          x: { ticks: { color: cssVar("--muted"), maxTicksLimit: 7 }, grid: { display: false } },
          y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border") } },
        },
      },
    };
  } else if (spec.type === "line") {
    config = {
      type: "line",
      data: {
        labels: spec.labels,
        datasets: [{
          label: spec.title,
          data: spec.values,
          borderColor: pal.emerald,
          backgroundColor: `${pal.emerald}26`,
          fill: true,
          tension: 0.3,
          pointRadius: 2.5,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: cssVar("--muted"), maxTicksLimit: 7 }, grid: { display: false } },
          y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border") } },
        },
      },
    };
  } else {
    config = {
      type: "bar",
      data: {
        labels: spec.labels,
        datasets: [{
          data: spec.values,
          backgroundColor: spec.labels.map((_, i) => colors[i % colors.length]),
          borderRadius: 4,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: cssVar("--muted"), maxRotation: 25 }, grid: { display: false } },
          y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border") }, beginAtZero: true },
        },
      },
    };
  }
  registry.set(canvasId, new Chart(el, config));
}
