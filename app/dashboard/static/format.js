/**
 * Formatting, unit conversion, and animated count-up helpers.
 */
const KM_TO_MI = 0.621371;
const M_TO_FT = 3.28084;

export function fmtDistance(km, unit = "km", decimals = 1) {
  const val = unit === "mi" ? km * KM_TO_MI : km;
  return `${val.toFixed(decimals)} ${unit}`;
}

export function fmtElevation(meters, unit = "km") {
  const val = unit === "mi" ? meters * M_TO_FT : meters;
  return `${Math.round(val).toLocaleString()} ${unit === "mi" ? "ft" : "m"}`;
}

export function fmtDuration(seconds) {
  const total = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

export function fmtPace(secPerKm, unit = "km") {
  if (!secPerKm || secPerKm <= 0) return "—";
  const adj = unit === "mi" ? secPerKm / KM_TO_MI : secPerKm;
  const mins = Math.floor(adj / 60);
  const secs = Math.round(adj % 60);
  const padded = secs === 60 ? `${mins + 1}:00` : `${mins}:${String(secs).padStart(2, "0")}`;
  return `${padded}/${unit}`;
}

export function fmtClock(seconds) {
  if (!seconds || seconds <= 0) return "—";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.round(seconds % 60);
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function renderInlineMd(str) {
  return escapeHtml(str)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, '<code class="inline-code">$1</code>');
}

export function animateCountUp(el, target, formatter, durationMs = 450) {
  if (!el) return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    el.textContent = formatter(target);
    return;
  }
  const start = performance.now();
  const from = 0;
  function frame(now) {
    const t = Math.min(1, (now - start) / durationMs);
    const eased = 1 - Math.pow(1 - t, 3);
    el.textContent = formatter(from + (target - from) * eased);
    if (t < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

export function setDeltaBadge(el, pct, { lowerIsBetter = false } = {}) {
  if (!el) return;
  if (pct === null || pct === undefined) {
    el.textContent = "—";
    el.className = "kpi-delta delta-flat";
    return;
  }
  const arrow = pct > 0 ? "▲" : pct < 0 ? "▼" : "•";
  const positive = lowerIsBetter ? pct < 0 : pct > 0;
  el.textContent = `${arrow} ${Math.abs(pct).toFixed(1)}%`;
  el.className = `kpi-delta ${pct === 0 ? "delta-flat" : positive ? "delta-up" : "delta-down"}`;
}
