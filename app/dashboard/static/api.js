/**
 * Lightweight memoized API client for VayuFit dashboard endpoints.
 */
const responseCache = new Map();

async function fetchJson(url, { bypassCache = false } = {}) {
  if (!bypassCache && responseCache.has(url)) {
    return responseCache.get(url);
  }
  const resp = await fetch(url, { headers: { Accept: "application/json" } });
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const err = await resp.json();
      if (err.error) msg = err.error;
    } catch {
      // keep default message
    }
    throw new Error(msg);
  }
  const data = await resp.json();
  responseCache.set(url, data);
  return data;
}

export function clearApiCache() {
  responseCache.clear();
}

function buildQuery(params) {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  });
  return sp.toString();
}

export function getOverview(params) {
  return fetchJson(`/api/dashboard/overview?${buildQuery(params)}`);
}

export function getCharts(params) {
  return fetchJson(`/api/dashboard/charts?${buildQuery(params)}`);
}

export function getActivities(params) {
  return fetchJson(`/api/dashboard/activities?${buildQuery(params)}`);
}

export function getActivityDetail(id, demo) {
  return fetchJson(`/api/dashboard/activities/${id}?demo=${demo ? 1 : 0}`);
}

export function getAiInsights(demo) {
  return fetchJson(`/api/dashboard/ai-insights?demo=${demo ? 1 : 0}`);
}

export async function saveGoals(payload, demo) {
  const resp = await fetch(`/api/dashboard/goals?demo=${demo ? 1 : 0}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `Failed to save goals (${resp.status})`);
  }
  clearApiCache();
  return resp.json();
}

export function getPlan(demo) {
  return fetchJson(`/api/dashboard/plan?demo=${demo ? 1 : 0}`);
}

export async function savePlan(days, demo) {
  const resp = await fetch(`/api/dashboard/plan?demo=${demo ? 1 : 0}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `Failed to save plan (${resp.status})`);
  }
  clearApiCache();
  return resp.json();
}

export async function logWorkout(payload, demo) {
  const resp = await fetch(`/api/dashboard/workouts?demo=${demo ? 1 : 0}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `Failed to log workout (${resp.status})`);
  }
  clearApiCache();
  return resp.json();
}

export async function sendCoachMessage(message, history, demo) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const resp = await fetch(`/api/dashboard/chat?demo=${demo ? 1 : 0}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, history }),
      signal: controller.signal,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.error || `Chat failed (${resp.status})`);
    }
    return resp.json();
  } finally {
    clearTimeout(timer);
  }
}

export function getStrengthAnalytics(params) {
  return fetchJson(`/api/dashboard/strength?${buildQuery(params)}`);
}

export async function uploadGpx(payload, demo) {
  const resp = await fetch(`/api/dashboard/gpx?demo=${demo ? 1 : 0}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.error || `GPX upload failed (${resp.status})`);
  }
  clearApiCache();
  return resp.json();
}
