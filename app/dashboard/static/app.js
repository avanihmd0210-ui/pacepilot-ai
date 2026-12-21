import {
  clearApiCache,
  getActivities,
  getActivityDetail,
  getAiInsights,
  getCharts,
  getOverview,
  getPlan,
  getStrengthAnalytics,
  logWorkout,
  saveGoals,
  savePlan,
  sendCoachMessage,
  uploadGpx,
} from "./api.js";
import {
  exportChartPng,
  getPalette,
  renderDetailStreamChart,
  renderE1rmChart,
  renderInlineChatChart,
  renderLoadChart,
  renderMuscleChart,
  renderPaceHrChart,
  renderRouteMap,
  renderSparkline,
  renderVolumeChart,
  renderZonesDonut,
  resetPaceHrZoom,
} from "./charts.js";
import { initExtras } from "./extras.js";
import {
  animateCountUp,
  escapeHtml,
  fmtClock,
  fmtDistance,
  fmtDuration,
  fmtElevation,
  fmtPace,
  renderInlineMd,
  setDeltaBadge,
} from "./format.js";

const urlParams = new URLSearchParams(window.location.search);
const savedThemeRaw = localStorage.getItem("vayufit_theme");
const state = {
  range: "30d",
  from: "",
  to: "",
  unit: localStorage.getItem("vayufit_unit") || "km",
  theme: savedThemeRaw === "light" ? "light" : "dark",
  colorblind: localStorage.getItem("vayufit_cb") === "1",
  demo: urlParams.get("demo") === "1" || urlParams.get("demo") === null,
  tab: (window.location.hash || "").replace("#", "") || "overview",
  volMetric: "distance_km",
  search: "",
  sport: "all",
  minKm: "",
  sort: "start_date",
  dir: "desc",
  page: 1,
  lastCharts: null,
  lastStrength: null,
  lastOverview: null,
  lastPlan: [],
  analyticsMode: "endurance",
  chatHistory: [],
  selectedGpxXml: "",
};

function applyTheme() {
  document.documentElement.setAttribute("data-theme", state.theme);
  const lbl = document.getElementById("theme-label");
  if (lbl) lbl.textContent = state.theme === "light" ? "Light" : "Dark";
  localStorage.setItem("vayufit_theme", state.theme);
}

function rerenderAllVisuals() {
  if (state.lastOverview) renderOverview(state.lastOverview);
  if (state.lastCharts) renderCharts(state.lastCharts);
  if (state.lastStrength) renderStrengthAnalytics(state.lastStrength);
  renderChatMessages();
  if (extras) extras.onThemeOrPaletteChange();
}

let extras = null;

const PAGE_META = {
  overview: ["Overview", "Your training snapshot at a glance"],
  analytics: ["Analytics", "Pace, HR zones, training load, consistency & PRs"],
  strength: ["Strength & PRs", "Lifting balance, e1RM progression & personal records"],
  recovery: ["Recovery & Readiness", "HRV, RHR, sleep & soreness check-in"],
  diet: ["Diet & Meal Plan", "Macro calculator, presets & daily nutrition log"],
  coach: ["AI Coach", "Weekly insights, recovery guidance & next workout"],
  activities: ["Activities", "Search, filter, inspect routes, splits & sets"],
  plan: ["Plan & Goals", "Your Mon–Sun workout split and race targets"],
};

function switchTab(tabName) {
  const valid = Object.keys(PAGE_META);
  state.tab = valid.includes(tabName) ? tabName : "overview";
  const [title, sub] = PAGE_META[state.tab];
  const titleEl = document.getElementById("page-title");
  const subEl = document.getElementById("page-sub");
  if (titleEl) titleEl.textContent = title;
  if (subEl) subEl.textContent = sub;

  document.querySelectorAll("[data-tab]").forEach((btn) => {
    const active = btn.dataset.tab === state.tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll("[data-tab-panel]").forEach((panel) => {
    panel.classList.toggle("hidden", panel.dataset.tabPanel !== state.tab);
  });
  if (window.location.hash !== `#${state.tab}`) {
    history.replaceState(null, "", `#${state.tab}`);
  }
  document.getElementById("sidebar").classList.remove("open");
  document.getElementById("sidebar-backdrop").classList.add("hidden");

  if (state.tab === "overview" && state.lastCharts) {
    renderVolumeChart(state.lastCharts.weekly_volume, state.volMetric, state.unit, state.colorblind);
  }
  if (state.tab === "analytics" && state.lastCharts) {
    if (state.analyticsMode === "strength" && state.lastStrength) {
      renderStrengthAnalytics(state.lastStrength);
    } else {
      renderPaceHrChart(state.lastCharts.pace_hr_trend, state.unit, state.colorblind);
      renderLoadChart(state.lastCharts.training_load, state.colorblind);
      renderZonesDonut(state.lastCharts.hr_zones, state.colorblind);
    }
  }
  if (extras) extras.onTabChange(state.tab);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function updateModeUi() {
  const badge = document.getElementById("mode-badge");
  const modeLabel = document.getElementById("mode-label");
  const csvLink = document.getElementById("btn-export-csv");
  const csvMenu = document.getElementById("btn-export-csv-menu");
  if (badge) {
    badge.textContent = state.demo ? "Demo Mode" : "Live Data";
    badge.className = `pill pill-btn ${state.demo ? "pill-demo" : "pill-live"}`;
  }
  const stripMode = document.getElementById("strip-mode");
  if (stripMode) {
    stripMode.textContent = state.demo ? "DEMO" : "LIVE";
    stripMode.style.color = state.demo ? "var(--sky)" : "var(--emerald)";
  }
  if (modeLabel) modeLabel.textContent = state.demo ? "Demo" : "Live";
  const csvHref = `/api/dashboard/export.csv?demo=${state.demo ? 1 : 0}`;
  if (csvLink) csvLink.href = csvHref;
  if (csvMenu) csvMenu.href = csvHref;
  updateDemoBanner();
}

function updateDemoBanner() {
  const banner = document.getElementById("demo-banner");
  if (!banner) return;
  const dismissed = localStorage.getItem("vayufit_demo_banner_dismissed") === "1";
  banner.classList.toggle("hidden", !state.demo || dismissed);
}

const SVG_CHECK = `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 5 5L20 7"/></svg>`;
const SVG_DOT = `<svg viewBox="0 0 24 24" width="10" height="10" fill="currentColor" aria-hidden="true"><circle cx="12" cy="12" r="5"/></svg>`;
const SVG_MINUS = `<svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M6 12h12"/></svg>`;

function renderWeekStrip() {
  const container = document.getElementById("week-strip-days");
  const todayTitleEl = document.getElementById("week-today-title");
  const todayBtn = document.getElementById("week-today-cta");
  if (!container || !todayTitleEl || !todayBtn) return;

  const plan = state.lastPlan || [];
  const completedMap = state.lastOverview?.week_completed || {};
  const now = new Date();
  const jsDow = now.getDay();
  const todayDow = jsDow === 0 ? 6 : jsDow - 1; // Mon=0..Sun=6
  const monday = new Date(now);
  monday.setHours(12, 0, 0, 0);
  monday.setDate(now.getDate() - todayDow);

  const dayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const pills = [];
  for (let i = 0; i < 7; i++) {
    const d = new Date(monday);
    d.setDate(monday.getDate() + i);
    const iso = d.toISOString().slice(0, 10);
    const planDay = plan.find((p) => p.day_of_week === i) || { day_name: dayNames[i], sport_type: "Rest", title: "Rest" };
    const doneSports = completedMap[iso] || [];
    const isDone = doneSports.length > 0;
    const isToday = i === todayDow;
    const isRest = String(planDay.sport_type || "").toLowerCase() === "rest";
    const cls = ["week-pill", isDone ? "done" : "", isToday ? "today" : "", !isDone && isRest ? "rest" : ""].filter(Boolean).join(" ");
    const icon = isDone ? SVG_CHECK : isRest ? SVG_MINUS : SVG_DOT;
    const statusText = isDone ? `Completed (${doneSports.join(", ")})` : isRest ? "Rest day" : `Planned: ${planDay.title}`;
    pills.push(
      `<button type="button" class="${cls}" role="listitem" data-week-dow="${i}" title="${escapeHtml(dayNames[i])} — ${escapeHtml(statusText)}" aria-label="${escapeHtml(dayNames[i])}: ${escapeHtml(statusText)}">
        <span class="wp-day">${dayNames[i]}</span>
        <span class="wp-dot">${icon}</span>
      </button>`
    );
  }
  container.innerHTML = pills.join("");
  container.querySelectorAll("[data-week-dow]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (Number(btn.dataset.weekDow) === todayDow) {
        openLogModalForToday();
      } else {
        switchTab("plan");
      }
    });
  });

  const todayIso = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const todayPlan = plan.find((p) => p.day_of_week === todayDow);
  const todayDone = (completedMap[todayIso] || []).length > 0;
  todayTitleEl.textContent = todayPlan ? todayPlan.title : "Open Session";
  if (todayDone) {
    todayBtn.innerHTML = `${SVG_CHECK} <span>Logged today</span>`;
    todayBtn.classList.add("is-done");
    todayBtn.classList.remove("btn-primary");
  } else {
    todayBtn.textContent = todayPlan && String(todayPlan.sport_type).toLowerCase() === "rest" ? "Log extra →" : "Done → Log it";
    todayBtn.classList.remove("is-done");
    todayBtn.classList.add("btn-primary");
  }
}

function openLogModalForToday() {
  const jsDow = new Date().getDay();
  const todayDow = jsDow === 0 ? 6 : jsDow - 1;
  const todayPlan = (state.lastPlan || []).find((p) => p.day_of_week === todayDow);
  openLogModal();
  if (!todayPlan) return;
  const sport = String(todayPlan.sport_type || "Run");
  const isStrength = sport === "WeightTraining";
  const targetTab = isStrength ? "strength" : "endurance";
  document.querySelectorAll("[data-log-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.logTab === targetTab);
  });
  document.getElementById("log-strength-form").classList.toggle("hidden", targetTab !== "strength");
  document.getElementById("log-endurance-form").classList.toggle("hidden", targetTab !== "endurance");
  document.getElementById("log-gpx-form").classList.toggle("hidden", true);
  if (isStrength) {
    document.getElementById("log-str-title").value = todayPlan.title || "Strength Session";
  } else if (["Run", "Ride", "Walk"].includes(sport)) {
    document.getElementById("log-end-sport").value = sport;
    document.getElementById("log-end-title").value = todayPlan.title || "";
  }
}

function showError(msg) {
  const el = document.getElementById("error-banner");
  if (!el) return;
  if (!msg) {
    el.classList.add("hidden");
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

function renderOverview(data) {
  state.lastOverview = data;
  const pal = getPalette(state.colorblind);
  document.getElementById("empty-state").classList.toggle("hidden", !data.empty);

  const k = data.kpis;
  animateCountUp(document.getElementById("val-distance"), k.distance_km.value, (v) => fmtDistance(v, state.unit));
  setDeltaBadge(document.getElementById("delta-distance"), k.distance_km.delta_pct);
  renderSparkline("spark-distance", k.distance_km.sparkline, pal.sky);

  animateCountUp(document.getElementById("val-time"), k.duration_s.value, (v) => fmtDuration(v));
  setDeltaBadge(document.getElementById("delta-time"), k.duration_s.delta_pct);
  renderSparkline("spark-time", k.duration_s.sparkline, pal.emerald);

  animateCountUp(document.getElementById("val-elevation"), k.elevation_m.value, (v) => fmtElevation(v, state.unit));
  setDeltaBadge(document.getElementById("delta-elevation"), k.elevation_m.delta_pct);
  renderSparkline("spark-elevation", k.elevation_m.sparkline, pal.amber);

  document.getElementById("val-pace").textContent = fmtPace(k.avg_pace_s_per_km.value, state.unit);
  setDeltaBadge(document.getElementById("delta-pace"), k.avg_pace_s_per_km.delta_pct, { lowerIsBetter: true });
  renderSparkline("spark-pace", k.avg_pace_s_per_km.sparkline, pal.violet);

  animateCountUp(document.getElementById("val-activities"), k.activity_count.value, (v) => `${Math.round(v)}`);
  setDeltaBadge(document.getElementById("delta-activities"), k.activity_count.delta_pct);
  renderSparkline("spark-activities", k.activity_count.sparkline, pal.orange);

  // Streaks & form badge
  document.getElementById("streak-label").textContent =
    `Current streak: ${data.streaks.current_days}d · Longest: ${data.streaks.longest_days}d`;
  const stripTsb = document.getElementById("strip-tsb");
  const stripStreak = document.getElementById("strip-streak");
  if (stripTsb) {
    const tsbVal = Number(data.form.tsb || 0);
    stripTsb.textContent = `TSB ${tsbVal >= 0 ? "+" : ""}${Math.round(tsbVal)}`;
    stripTsb.style.color = tsbVal < -20 ? "var(--coral)" : "var(--emerald)";
  }
  if (stripStreak) stripStreak.textContent = `${data.streaks.current_days}d`;
  const formPill = document.getElementById("form-zone-pill");
  formPill.textContent = `${data.form.zone} (${data.form.tsb >= 0 ? "+" : ""}${data.form.tsb})`;
  formPill.className = `pill ${data.form.zone === "overtrained" ? "pill-warn" : data.form.zone === "fresh" ? "pill-live" : ""}`;
  document.getElementById("load-source-label").textContent =
    data.load_source === "trimp" ? "TRIMP load" : "Distance proxy load";

  // Goals rings
  const g = data.goals;
  const circ = 314.16;
  const weeklyPct = Math.min(100, Math.round((g.weekly_distance_done_km / Math.max(1, g.weekly_distance_goal_km)) * 100));
  document.getElementById("ring-weekly").style.strokeDashoffset = String(circ * (1 - weeklyPct / 100));
  document.getElementById("ring-weekly-pct").textContent = `${weeklyPct}%`;
  document.getElementById("ring-weekly-cap").textContent =
    `${fmtDistance(g.weekly_distance_done_km, state.unit)} / ${fmtDistance(g.weekly_distance_goal_km, state.unit, 0)}`;

  document.getElementById("ring-readiness").style.strokeDashoffset = String(circ * (1 - g.readiness_pct / 100));
  document.getElementById("ring-ready-pct").textContent = `${g.readiness_pct}%`;
  document.getElementById("ring-ready-cap").textContent = g.readiness_label;

  const raceParts = [];
  if (g.race_name) raceParts.push(`<strong>${escapeHtml(g.race_name)}</strong>`);
  if (g.days_to_race !== null && g.days_to_race !== undefined) raceParts.push(`${g.days_to_race} days out`);
  if (g.projected_time_s) raceParts.push(`Projected finish: <span class="mono">${fmtClock(g.projected_time_s)}</span>`);
  if (g.race_target_time_s) raceParts.push(`Target: <span class="mono">${fmtClock(g.race_target_time_s)}</span>`);
  document.getElementById("goal-meta").innerHTML = raceParts.length
    ? raceParts.join(" · ")
    : "Set a race date and target time via <strong>Edit Goals</strong> to see finish projections.";
  document.getElementById("race-subtitle").textContent = g.race_name || "Weekly distance & race target";
}

function renderCharts(data) {
  state.lastCharts = data;
  renderVolumeChart(data.weekly_volume, state.volMetric, state.unit, state.colorblind);
  renderPaceHrChart(data.pace_hr_trend, state.unit, state.colorblind);
  renderLoadChart(data.training_load, state.colorblind);
  renderZonesDonut(data.hr_zones, state.colorblind);
  document.getElementById("zone-source-label").textContent = `Zones via ${data.zone_source.toUpperCase()} (minutes)`;
  renderHeatmap(data.heatmap);
  renderPrs(data.personal_records);
}

function renderHeatmap(entries) {
  const grid = document.getElementById("heatmap-grid");
  if (!grid) return;
  const map = new Map(entries.map((e) => [e.date, e]));
  const today = new Date();
  const cells = [];
  for (let i = 363; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    const key = d.toISOString().slice(0, 10);
    const info = map.get(key);
    const level = !info ? 0 : (info.count >= 2 || info.minutes >= 75 ? 3 : info.minutes >= 45 ? 2 : 1);
    const title = info
      ? `${key}: ${info.count} session(s), ${info.distance_km} km, ${info.minutes} min`
      : `${key}: Rest day`;
    cells.push(`<div class="heat-cell hl-${level}" title="${escapeHtml(title)}" role="gridcell" aria-label="${escapeHtml(title)}"></div>`);
  }
  grid.innerHTML = cells.join("");
}

function renderPrs(prs) {
  const list = document.getElementById("pr-list");
  if (!list) return;
  if (!prs || prs.length === 0) {
    list.innerHTML = `<div class="card-sub">No personal records yet. Keep logging!</div>`;
    return;
  }
  list.innerHTML = prs
    .map(
      (pr) => `
      <div class="pr-row">
        <div>
          <span class="pr-label">${escapeHtml(pr.label)}</span>
          <span class="pr-date">${escapeHtml(pr.date)}${pr.estimated ? " · est." : ""}</span>
        </div>
        <span class="pr-val">${escapeHtml(pr.value)}</span>
      </div>`
    )
    .join("");
}

function renderAiInsights(data) {
  document.getElementById("ai-headline").textContent = data.headline;
  const pill = document.getElementById("ai-source-pill");
  pill.textContent = data.guardrail_triggered ? "Safety Guardrail" : (data.source === "gemini" ? "Gemini AI" : "Coach Engine");
  pill.className = `pill ${data.guardrail_triggered ? "pill-warn" : data.source === "gemini" ? "pill-live" : ""}`;

  const wentWell = (data.went_well || []).map((b) => `<li>${renderInlineMd(b)}</li>`).join("");
  const watchOut = (data.watch_out || []).map((b) => `<li>${renderInlineMd(b)}</li>`).join("");
  document.getElementById("ai-body").innerHTML = `
    <div><strong>What went well</strong><ul>${wentWell}</ul></div>
    <div><strong>Watch out</strong><ul>${watchOut}</ul></div>
    <div><strong>Recovery</strong><p class="card-sub">${escapeHtml(data.recovery_advice)}</p></div>
  `;
  document.getElementById("ai-next-title").textContent = data.recommended_workout_title;
  document.getElementById("ai-next-detail").textContent = data.recommended_workout_detail;
  document.getElementById("ai-next-reason").textContent = `Why: ${data.reasoning}`;
  const preview = document.getElementById("ov-coach-preview");
  if (preview) preview.textContent = data.recommended_workout_title;
}

async function loadExplorer() {
  const data = await getActivities({
    demo: state.demo ? 1 : 0,
    q: state.search,
    sport: state.sport,
    min_km: state.minKm,
    sort: state.sort,
    dir: state.dir,
    page: state.page,
    limit: 15,
  });
  document.getElementById("explorer-count").textContent = `${data.total} session(s) · click any row for details`;
  document.getElementById("page-info").textContent = `Page ${data.page} of ${data.pages}`;
  document.getElementById("page-prev").disabled = data.page <= 1;
  document.getElementById("page-next").disabled = data.page >= data.pages;

  const tbody = document.getElementById("activity-tbody");
  if (!data.items.length) {
    tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--muted);padding:24px">No matching activities found.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.items
    .map(
      (a) => `
      <tr tabindex="0" data-act-id="${a.id}" aria-label="Open ${escapeHtml(a.title)} details">
        <td class="mono">${escapeHtml(a.date)}</td>
        <td><strong>${escapeHtml(a.title)}</strong></td>
        <td><span class="pill">${escapeHtml(a.sport_type)}</span></td>
        <td class="mono">${a.distance_m > 0 ? fmtDistance(a.distance_m / 1000, state.unit, 2) : (a.total_volume_kg > 0 ? `${Math.round(a.total_volume_kg).toLocaleString()} kg` : "—")}</td>
        <td class="mono">${fmtDuration(a.duration_s)}</td>
        <td class="mono">${fmtPace(a.pace_s_per_km, state.unit)}</td>
        <td class="mono">${a.avg_hr ? `${a.avg_hr} bpm` : "—"}</td>
        <td class="mono">${a.elevation_gain_m ? fmtElevation(a.elevation_gain_m, state.unit) : "—"}</td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll("tr[data-act-id]").forEach((row) => {
    const open = () => openActivityDrawer(Number(row.dataset.actId));
    row.addEventListener("click", open);
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
  });
}

async function openActivityDrawer(id) {
  const drawer = document.getElementById("activity-drawer");
  const backdrop = document.getElementById("drawer-backdrop");
  drawer.classList.remove("hidden");
  backdrop.classList.remove("hidden");

  try {
    const d = await getActivityDetail(id, state.demo);
    document.getElementById("drawer-sport").textContent = d.sport_type;
    document.getElementById("drawer-title").textContent = d.title;
    document.getElementById("drawer-date").textContent = `${d.date} · Source: ${d.data_source}`;

    const stats = [
      ["Distance", d.distance_m > 0 ? fmtDistance(d.distance_m / 1000, state.unit, 2) : "—"],
      ["Time", fmtDuration(d.duration_s)],
      ["Pace", fmtPace(d.pace_s_per_km, state.unit)],
      ["Avg HR", d.avg_hr ? `${d.avg_hr} bpm` : "—"],
      ["Elevation", d.elevation_gain_m ? fmtElevation(d.elevation_gain_m, state.unit) : "—"],
      ["Volume / TRIMP", d.total_volume_kg > 0 ? `${Math.round(d.total_volume_kg)} kg` : (d.trimp ? `${d.trimp}` : "—")],
    ];
    document.getElementById("drawer-stats").innerHTML = stats
      .map(([k, v]) => `<div class="d-stat"><span>${k}</span><strong>${escapeHtml(v)}</strong></div>`)
      .join("");

    renderRouteMap(d.route);

    const elevSec = document.getElementById("drawer-elev-sec");
    if (d.stream) {
      elevSec.classList.remove("hidden");
      renderDetailStreamChart(d.stream, state.unit, state.colorblind);
    } else {
      elevSec.classList.add("hidden");
    }

    const splitsSec = document.getElementById("drawer-splits-sec");
    if (d.splits && d.splits.length) {
      splitsSec.classList.remove("hidden");
      document.getElementById("drawer-splits-body").innerHTML = d.splits
        .map((s) => `<tr><td class="mono">#${s.split_index}</td><td class="mono">${(s.distance_m / 1000).toFixed(2)} km</td><td class="mono">${fmtPace(s.pace_s_per_km, state.unit)}</td><td class="mono">${s.avg_hr || "—"}</td></tr>`)
        .join("");
    } else {
      splitsSec.classList.add("hidden");
    }

    const setsSec = document.getElementById("drawer-sets-sec");
    if (d.sets && d.sets.length) {
      setsSec.classList.remove("hidden");
      document.getElementById("drawer-sets-body").innerHTML = d.sets
        .map((s) => `<tr><td>${escapeHtml(s.exercise_name)}</td><td class="mono">${s.set_index}</td><td class="mono">${s.weight_kg} kg</td><td class="mono">${s.reps}</td></tr>`)
        .join("");
    } else {
      setsSec.classList.add("hidden");
    }

    const briefSec = document.getElementById("drawer-briefing-sec");
    if (d.briefing) {
      briefSec.classList.remove("hidden");
      document.getElementById("drawer-briefing").innerHTML = renderInlineMd(d.briefing);
    } else {
      briefSec.classList.add("hidden");
    }
  } catch (err) {
    showError(err.message);
  }
}

function closeOverlays() {
  document.getElementById("activity-drawer").classList.add("hidden");
  document.getElementById("drawer-backdrop").classList.add("hidden");
  document.getElementById("goals-modal").classList.add("hidden");
  document.getElementById("log-modal").classList.add("hidden");
  document.getElementById("plan-modal").classList.add("hidden");
  document.getElementById("settings-menu").classList.add("hidden");
  document.getElementById("btn-settings").setAttribute("aria-expanded", "false");
  if (extras) extras.closeOverlays();
}

let toastTimer = null;
function showToast(message) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = message;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 2400);
}

function renderPlan(days) {
  state.lastPlan = days || [];
  const grid = document.getElementById("plan-grid");
  if (!grid) return;
  const jsDow = new Date().getDay();
  const todayDow = jsDow === 0 ? 6 : jsDow - 1; // convert Sun=0..Sat=6 -> Mon=0..Sun=6
  grid.innerHTML = state.lastPlan
    .map((d) => {
      const isToday = d.day_of_week === todayDow;
      const badge = d.sport_type === "WeightTraining" ? "Lift" : d.sport_type;
      return `
        <div class="plan-day${isToday ? " today" : ""}">
          <div class="plan-day-head">
            <span class="plan-day-name">${escapeHtml(d.day_name.slice(0, 3))}${isToday ? " · Today" : ""}</span>
            <span class="pill">${escapeHtml(badge)}</span>
          </div>
          <div class="plan-day-title">${escapeHtml(d.title)}</div>
          <div class="plan-day-notes">${escapeHtml(d.notes || "")}</div>
        </div>`;
    })
    .join("");
}

function openPlanModal() {
  const rows = document.getElementById("plan-editor-rows");
  const sports = ["WeightTraining", "Run", "Ride", "Walk", "Rest"];
  rows.innerHTML = state.lastPlan
    .map(
      (d) => `
      <div class="plan-edit-row" data-dow="${d.day_of_week}">
        <span class="day-tag">${escapeHtml(d.day_name)}</span>
        <select data-field="sport_type" aria-label="${escapeHtml(d.day_name)} sport">
          ${sports.map((s) => `<option value="${s}"${d.sport_type === s ? " selected" : ""}>${s === "WeightTraining" ? "Weight Training" : s}</option>`).join("")}
        </select>
        <input type="text" data-field="title" value="${escapeHtml(d.title)}" placeholder="Workout title" aria-label="${escapeHtml(d.day_name)} title">
        <input type="text" data-field="notes" value="${escapeHtml(d.notes || "")}" placeholder="Sets, distance, or notes" aria-label="${escapeHtml(d.day_name)} notes">
      </div>`
    )
    .join("");
  document.getElementById("plan-modal").classList.remove("hidden");
}

function openLogModal() {
  const todayIso = new Date().toISOString().slice(0, 10);
  document.getElementById("log-str-date").value = todayIso;
  document.getElementById("log-end-date").value = todayIso;
  document.getElementById("log-modal").classList.remove("hidden");
}

function setLoadingShimmer(active) {
  document.querySelectorAll(".skeleton-target").forEach((el) => {
    el.classList.toggle("is-loading", active);
  });
}

async function refreshAll() {
  showError("");
  updateModeUi();
  setLoadingShimmer(true);
  const base = { range: state.range, from: state.from, to: state.to, demo: state.demo ? 1 : 0 };
  try {
    const [overview, charts, strength, insights, planData] = await Promise.all([
      getOverview(base),
      getCharts(base),
      getStrengthAnalytics(base),
      getAiInsights(state.demo),
      getPlan(state.demo),
    ]);
    renderOverview(overview);
    renderCharts(charts);
    renderStrengthAnalytics(strength);
    renderAiInsights(insights);
    renderPlan(planData.days);
    renderWeekStrip();
    if (extras) extras.onDataUpdated(overview, charts, strength);
    await loadExplorer();
  } catch (err) {
    showError(`Unable to load dashboard data: ${err.message}`);
  } finally {
    setLoadingShimmer(false);
  }
}

function renderStrengthAnalytics(data) {
  state.lastStrength = data;
  document.getElementById("str-total-vol").textContent = `${Math.round(data.total_volume_kg || 0).toLocaleString()} kg`;
  document.getElementById("str-total-sets").textContent = `${data.total_sets || 0}`;
  document.getElementById("str-push-pull").textContent = data.push_pull_ratio ? `${data.push_pull_ratio.toFixed(2)}` : "—";
  document.getElementById("str-upper-lower").textContent = data.upper_lower_ratio ? `${data.upper_lower_ratio.toFixed(2)}` : "—";
  renderMuscleChart(data.muscle_volumes || [], state.colorblind);

  const select = document.getElementById("str-exercise-select");
  const exercises = data.exercises || [];
  const prev = select.value;
  select.innerHTML = exercises.length
    ? exercises.map((ex) => `<option value="${escapeHtml(ex)}">${escapeHtml(ex)}</option>`).join("")
    : `<option value="">No lifts logged</option>`;
  const chosen = exercises.includes(prev) ? prev : exercises[0];
  if (chosen) {
    select.value = chosen;
    renderE1rmChart(chosen, (data.e1rm_series || {})[chosen] || [], state.colorblind);
  }
}

function bindEvents() {
  // Primary sidebar nav & quick-explore cards
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.gotoTab));
  });
  const sb = document.getElementById("sidebar");
  const sbBg = document.getElementById("sidebar-backdrop");
  document.getElementById("sidebar-open").addEventListener("click", () => {
    sb.classList.add("open");
    sbBg.classList.remove("hidden");
  });
  document.getElementById("sidebar-close").addEventListener("click", () => {
    sb.classList.remove("open");
    sbBg.classList.add("hidden");
  });
  sbBg.addEventListener("click", () => {
    sb.classList.remove("open");
    sbBg.classList.add("hidden");
  });
  document.getElementById("coach-log-btn").addEventListener("click", openLogModalForToday);
  document.getElementById("week-today-cta").addEventListener("click", openLogModalForToday);
  document.getElementById("demo-banner-live").addEventListener("click", () => {
    state.demo = false;
    state.page = 1;
    clearApiCache();
    refreshAll();
  });
  document.getElementById("demo-banner-dismiss").addEventListener("click", () => {
    localStorage.setItem("vayufit_demo_banner_dismissed", "1");
    updateDemoBanner();
  });

  // AI Coach interactive chat
  document.getElementById("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("chat-input");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    await submitChatMessage(msg);
  });
  document.querySelectorAll("[data-chat-prompt]").forEach((chip) => {
    chip.addEventListener("click", () => submitChatMessage(chip.dataset.chatPrompt));
  });
  document.getElementById("chat-clear").addEventListener("click", () => {
    state.chatHistory = [];
    renderChatMessages();
  });

  // Compact segmented date-range controls
  document.querySelectorAll("[data-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.range = btn.dataset.range;
      document.querySelectorAll("[data-range]").forEach((b) => b.classList.toggle("active", b === btn));
      document.getElementById("custom-range-bar").classList.toggle("hidden", state.range !== "custom");
      if (state.range !== "custom") refreshAll();
    });
  });

  document.getElementById("apply-custom-range").addEventListener("click", () => {
    state.from = document.getElementById("range-from").value;
    state.to = document.getElementById("range-to").value;
    if (state.from && state.to) refreshAll();
  });

  // Settings popover
  const settingsBtn = document.getElementById("btn-settings");
  const settingsMenu = document.getElementById("settings-menu");
  settingsBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const opening = settingsMenu.classList.contains("hidden");
    settingsMenu.classList.toggle("hidden", !opening);
    settingsBtn.setAttribute("aria-expanded", String(opening));
  });
  document.addEventListener("click", (e) => {
    if (!settingsMenu.contains(e.target) && e.target !== settingsBtn) {
      settingsMenu.classList.add("hidden");
      settingsBtn.setAttribute("aria-expanded", "false");
    }
  });

  document.querySelectorAll("[data-vol-metric]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-vol-metric]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.volMetric = btn.dataset.volMetric;
      if (state.lastCharts) renderVolumeChart(state.lastCharts.weekly_volume, state.volMetric, state.unit, state.colorblind);
    });
  });

  document.getElementById("toggle-unit").addEventListener("click", () => {
    state.unit = state.unit === "km" ? "mi" : "km";
    localStorage.setItem("vayufit_unit", state.unit);
    document.getElementById("unit-label").textContent = state.unit;
    if (state.lastOverview) renderOverview(state.lastOverview);
    if (state.lastCharts) renderCharts(state.lastCharts);
    loadExplorer();
  });

  document.getElementById("toggle-cb").addEventListener("click", (e) => {
    state.colorblind = !state.colorblind;
    localStorage.setItem("vayufit_cb", state.colorblind ? "1" : "0");
    document.documentElement.setAttribute("data-palette", state.colorblind ? "okabe-ito" : "default");
    e.currentTarget.setAttribute("aria-pressed", String(state.colorblind));
    document.getElementById("cb-label").textContent = state.colorblind ? "On" : "Off";
    rerenderAllVisuals();
  });

  const flipMode = () => {
    state.demo = !state.demo;
    state.page = 1;
    clearApiCache();
    refreshAll();
  };
  document.getElementById("toggle-mode").addEventListener("click", flipMode);
  document.getElementById("mode-badge").addEventListener("click", flipMode);

  document.getElementById("empty-try-demo").addEventListener("click", () => {
    state.demo = true;
    clearApiCache();
    refreshAll();
  });

  document.getElementById("toggle-theme").addEventListener("click", () => {
    state.theme = state.theme === "light" ? "dark" : "light";
    applyTheme();
    rerenderAllVisuals();
  });

  document.getElementById("btn-reset-zoom").addEventListener("click", resetPaceHrZoom);
  document.querySelectorAll("[data-export-png]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.exportPng;
      exportChartPng(id);
      showToast(`Exported vayufit_${id}.png`);
    });
  });

  let debounce;
  document.getElementById("filter-search").addEventListener("input", (e) => {
    clearTimeout(debounce);
    debounce = setTimeout(() => { state.search = e.target.value; state.page = 1; loadExplorer(); }, 220);
  });
  document.getElementById("filter-sport").addEventListener("change", (e) => {
    state.sport = e.target.value; state.page = 1; loadExplorer();
  });
  document.getElementById("filter-min-km").addEventListener("input", (e) => {
    state.minKm = e.target.value; state.page = 1; loadExplorer();
  });
  document.querySelectorAll(".sort-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.dataset.sort;
      state.dir = state.sort === col && state.dir === "desc" ? "asc" : "desc";
      state.sort = col;
      loadExplorer();
    });
  });

  document.getElementById("page-prev").addEventListener("click", () => { if (state.page > 1) { state.page--; loadExplorer(); } });
  document.getElementById("page-next").addEventListener("click", () => { state.page++; loadExplorer(); });

  document.getElementById("drawer-close").addEventListener("click", closeOverlays);
  document.getElementById("drawer-backdrop").addEventListener("click", closeOverlays);
  document.getElementById("goals-close").addEventListener("click", closeOverlays);
  document.getElementById("goals-cancel").addEventListener("click", closeOverlays);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeOverlays(); });

  document.getElementById("btn-edit-goals").addEventListener("click", () => {
    const g = state.lastOverview?.goals || {};
    document.getElementById("goal-weekly-km").value = g.weekly_distance_goal_km || 40;
    document.getElementById("goal-race-name").value = g.race_name || "";
    document.getElementById("goal-race-date").value = g.race_date || "";
    document.getElementById("goal-race-dist").value = g.race_distance_km || "";
    document.getElementById("goal-target-min").value = g.race_target_time_s ? Math.round(g.race_target_time_s / 60) : "";
    document.getElementById("goals-modal").classList.remove("hidden");
  });

  document.getElementById("goals-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const targetMin = document.getElementById("goal-target-min").value;
    try {
      await saveGoals(
        {
          weekly_distance_goal_km: document.getElementById("goal-weekly-km").value,
          race_name: document.getElementById("goal-race-name").value,
          race_date: document.getElementById("goal-race-date").value,
          race_distance_km: document.getElementById("goal-race-dist").value,
          race_target_time_s: targetMin ? Number(targetMin) * 60 : null,
        },
        state.demo
      );
      closeOverlays();
      showToast("Goals saved!");
      refreshAll();
    } catch (err) {
      showError(err.message);
    }
  });

  // + Log Workout modal (Strength | Endurance | GPX Upload)
  document.getElementById("btn-open-log").addEventListener("click", openLogModal);
  document.getElementById("log-close").addEventListener("click", closeOverlays);
  document.getElementById("log-cancel-1").addEventListener("click", closeOverlays);
  document.getElementById("log-cancel-2").addEventListener("click", closeOverlays);
  document.getElementById("log-cancel-3").addEventListener("click", closeOverlays);

  document.querySelectorAll("[data-analytics-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-analytics-mode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.analyticsMode = btn.dataset.analyticsMode;
      document.getElementById("analytics-endurance").classList.toggle("hidden", state.analyticsMode !== "endurance");
      document.getElementById("analytics-strength").classList.toggle("hidden", state.analyticsMode !== "strength");
      if (state.analyticsMode === "strength" && state.lastStrength) {
        renderStrengthAnalytics(state.lastStrength);
      } else if (state.lastCharts) {
        renderPaceHrChart(state.lastCharts.pace_hr_trend, state.unit, state.colorblind);
        renderLoadChart(state.lastCharts.training_load, state.colorblind);
        renderZonesDonut(state.lastCharts.hr_zones, state.colorblind);
      }
    });
  });

  document.getElementById("str-exercise-select").addEventListener("change", (e) => {
    const ex = e.target.value;
    if (ex && state.lastStrength) {
      renderE1rmChart(ex, (state.lastStrength.e1rm_series || {})[ex] || [], state.colorblind);
    }
  });

  document.querySelectorAll("[data-log-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-log-tab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.logTab;
      document.getElementById("log-strength-form").classList.toggle("hidden", tab !== "strength");
      document.getElementById("log-endurance-form").classList.toggle("hidden", tab !== "endurance");
      document.getElementById("log-gpx-form").classList.toggle("hidden", tab !== "gpx");
    });
  });

  const gpxInput = document.getElementById("log-gpx-file");
  const gpxDrop = document.getElementById("gpx-dropzone");
  const gpxLabel = document.getElementById("gpx-file-label");
  const readGpxFile = (file) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.selectedGpxXml = String(reader.result || "");
      gpxLabel.textContent = `Selected: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
    };
    reader.readAsText(file);
  };
  gpxInput.addEventListener("change", (e) => readGpxFile(e.target.files[0]));
  gpxDrop.addEventListener("dragover", (e) => { e.preventDefault(); gpxDrop.classList.add("dragover"); });
  gpxDrop.addEventListener("dragleave", () => gpxDrop.classList.remove("dragover"));
  gpxDrop.addEventListener("drop", (e) => {
    e.preventDefault();
    gpxDrop.classList.remove("dragover");
    readGpxFile(e.dataTransfer.files[0]);
  });

  document.getElementById("log-gpx-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedGpxXml) {
      showError("Please choose or drop a .gpx file first.");
      return;
    }
    try {
      const res = await uploadGpx(
        {
          gpx_xml: state.selectedGpxXml,
          sport_type: document.getElementById("log-gpx-sport").value,
          title: document.getElementById("log-gpx-title").value,
        },
        state.demo
      );
      state.selectedGpxXml = "";
      gpxLabel.textContent = "Drop a .gpx file here or click to browse";
      e.target.reset();
      closeOverlays();
      showToast(`Imported ${res.title} (${res.distance_km} km, ${res.gps_points} GPS pts)!`);
      refreshAll();
    } catch (err) {
      showError(err.message);
    }
  });

  document.getElementById("log-strength-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await logWorkout(
        {
          kind: "strength",
          title: document.getElementById("log-str-title").value,
          date: document.getElementById("log-str-date").value,
          duration_min: document.getElementById("log-str-dur").value || null,
          description: document.getElementById("log-str-desc").value,
        },
        state.demo
      );
      closeOverlays();
      e.target.reset();
      showToast(`Logged ${res.title} (${Math.round(res.total_volume_kg || 0).toLocaleString()} kg)!`);
      refreshAll();
    } catch (err) {
      showError(err.message);
    }
  });

  document.getElementById("log-endurance-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await logWorkout(
        {
          kind: "endurance",
          sport_type: document.getElementById("log-end-sport").value,
          title: document.getElementById("log-end-title").value,
          date: document.getElementById("log-end-date").value,
          distance_km: document.getElementById("log-end-dist").value,
          duration_min: document.getElementById("log-end-dur").value,
          avg_hr: document.getElementById("log-end-hr").value || null,
          elevation_gain_m: document.getElementById("log-end-elev").value || 0,
        },
        state.demo
      );
      closeOverlays();
      e.target.reset();
      showToast(`Logged ${res.title}!`);
      refreshAll();
    } catch (err) {
      showError(err.message);
    }
  });

  // My Weekly Plan modal
  document.getElementById("btn-edit-plan").addEventListener("click", openPlanModal);
  document.getElementById("plan-close").addEventListener("click", closeOverlays);
  document.getElementById("plan-cancel").addEventListener("click", closeOverlays);

  document.getElementById("plan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const days = Array.from(document.querySelectorAll("#plan-editor-rows .plan-edit-row")).map((row) => ({
      day_of_week: Number(row.dataset.dow),
      sport_type: row.querySelector('[data-field="sport_type"]').value,
      title: row.querySelector('[data-field="title"]').value,
      notes: row.querySelector('[data-field="notes"]').value,
    }));
    try {
      await savePlan(days, state.demo);
      closeOverlays();
      showToast("Weekly workout plan saved!");
      refreshAll();
    } catch (err) {
      showError(err.message);
    }
  });
}

function renderChatMessages(typing = false) {
  const box = document.getElementById("chat-messages");
  if (!box) return;
  const welcome = {
    role: "assistant",
    text: "Hey! I'm **VayuFit**, your AI coach. Ask me anything about your **weekly progress**, **fatigue (TSB)**, **today's planned workout**, **PRs**, or say **chart my bench press** / **show my HR zones**!",
    source: "ready",
  };
  const items = state.chatHistory.length ? state.chatHistory : [welcome];
  box.innerHTML = items
    .map((m, idx) => {
      const meta = m.role === "assistant" && m.source && m.source !== "ready"
        ? `<span class="chat-meta">${escapeHtml(m.source === "gemini" ? "Gemini AI" : "Coach Engine")}</span>`
        : "";
      const body = m.role === "assistant" ? renderInlineMd(m.text) : escapeHtml(m.text);
      const chartHtml = m.chart
        ? `<div class="chat-chart-wrap"><div class="chat-chart-title">${escapeHtml(m.chart.title)}</div><div class="chat-chart-box"><canvas id="chat-chart-${idx}"></canvas></div></div>`
        : "";
      return `<div class="chat-msg ${m.role}">${body}${chartHtml}${meta}</div>`;
    })
    .join("");
  items.forEach((m, idx) => {
    if (m.chart) renderInlineChatChart(`chat-chart-${idx}`, m.chart, state.colorblind);
  });
  if (typing) {
    box.innerHTML += `<div class="chat-msg assistant" aria-label="Coach is thinking">Thinking…</div>`;
  }
  box.scrollTop = box.scrollHeight;
}

async function submitChatMessage(msg) {
  const sendBtn = document.getElementById("chat-send");
  const prior = [...state.chatHistory];
  state.chatHistory.push({ role: "user", text: msg });
  renderChatMessages(true);
  if (sendBtn) sendBtn.disabled = true;
  try {
    const res = await sendCoachMessage(msg, prior, state.demo);
    state.chatHistory.push({ role: "assistant", text: res.reply, source: res.source, chart: res.chart || null });
  } catch (err) {
    state.chatHistory.push({ role: "assistant", text: `Sorry — ${err.message}`, source: "error" });
  } finally {
    if (sendBtn) sendBtn.disabled = false;
    renderChatMessages(false);
  }
}

function openLogModalForMuscle(title) {
  openLogModal();
  document.querySelectorAll("[data-log-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.logTab === "strength");
  });
  document.getElementById("log-strength-form").classList.remove("hidden");
  document.getElementById("log-endurance-form").classList.add("hidden");
  document.getElementById("log-gpx-form").classList.add("hidden");
  document.getElementById("log-str-title").value = title || "Strength Session";
}

applyTheme();
document.documentElement.setAttribute("data-palette", state.colorblind ? "okabe-ito" : "default");
document.getElementById("unit-label").textContent = state.unit;
document.getElementById("cb-label").textContent = state.colorblind ? "On" : "Off";
document.getElementById("toggle-cb").setAttribute("aria-pressed", String(state.colorblind));
bindEvents();
extras = initExtras({
  getState: () => state,
  switchTab,
  openLogModal,
  openLogModalForMuscle,
  showToast,
});
renderChatMessages();
switchTab(state.tab);
refreshAll();
