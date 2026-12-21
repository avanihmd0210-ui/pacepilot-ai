/**
 * Modular interactive extensions for VayuFit dashboard:
 * - Interactive Dual-Body Muscle Map (backed by live/demo strength analytics)
 * - Strength & PRs tab (balance bars, PR board, synced e1RM & muscle charts)
 * - Recovery & Readiness tab (TSB-informed readiness + soreness sliders + HRV/RHR trend)
 * - Diet & Meal Plan tab (macro calculator, presets, meal log persisted in localStorage)
 * - Daily Target Alerts & Custom Reminders drawer
 * - Website Guide modal & Invite Friends modal
 * - Floating heatmap tooltip & keyboard shortcuts (1-8, /, Esc)
 */
import { escapeHtml } from "./format.js";

const EXTRAS_KEY = "vayufit_extras_v1";

const DEFAULT_MEALS = [
  { id: 1, slot: "Breakfast", name: "Oats, Banana & Whey Protein", kcal: 540, p: 36, c: 68 },
  { id: 2, slot: "Lunch", name: "Grilled Paneer / Chicken Rice Bowl", kcal: 680, p: 44, c: 74 },
  { id: 3, slot: "Pre/Post Workout", name: "Greek Yogurt & Dates", kcal: 290, p: 18, c: 42 },
];

const DEFAULT_REMINDERS = [
  { id: 1, title: "Pre-workout hydration (500 ml)", time: "17:30", category: "Hydration", enabled: true },
  { id: 2, title: "Log today's planned workout", time: "20:00", category: "Workout", enabled: true },
];

const MUSCLE_CATALOG = {
  chest: { name: "Chest", aliases: ["chest", "pecs"], targetVol: 9500, defaultSets: 12, targetSets: 12, recovery: "86%", strength: "High", last: "2d ago" },
  shoulders: { name: "Shoulders", aliases: ["shoulders", "delts", "shoulder"], targetVol: 9000, defaultSets: 8, targetSets: 12, recovery: "92%", strength: "Good", last: "3d ago" },
  biceps: { name: "Biceps / Arms", aliases: ["biceps", "arms"], targetVol: 6500, defaultSets: 4, targetSets: 10, recovery: "98%", strength: "Low Vol", last: "5d ago" },
  core: { name: "Core", aliases: ["core", "abs"], targetVol: 5000, defaultSets: 3, targetSets: 10, recovery: "100%", strength: "Needs Work", last: "6d ago" },
  quads: { name: "Quads", aliases: ["quads", "quadriceps"], targetVol: 9000, defaultSets: 13, targetSets: 12, recovery: "68%", strength: "Peak", last: "1d ago" },
  upperback: { name: "Upper Back / Traps", aliases: ["back", "traps", "upper back"], targetVol: 11000, defaultSets: 12, targetSets: 12, recovery: "84%", strength: "High", last: "2d ago" },
  lats: { name: "Lats", aliases: ["lats", "back"], targetVol: 10000, defaultSets: 8, targetSets: 12, recovery: "88%", strength: "Good", last: "2d ago" },
  triceps: { name: "Triceps", aliases: ["triceps"], targetVol: 7000, defaultSets: 7, targetSets: 10, recovery: "90%", strength: "Good", last: "2d ago" },
  glutes: { name: "Glutes", aliases: ["glutes"], targetVol: 9000, defaultSets: 11, targetSets: 10, recovery: "72%", strength: "High", last: "1d ago" },
  hamstrings: { name: "Hamstrings", aliases: ["hamstrings"], targetVol: 8000, defaultSets: 4, targetSets: 10, recovery: "94%", strength: "Needs Work", last: "4d ago" },
  calves: { name: "Calves", aliases: ["calves"], targetVol: 5500, defaultSets: 6, targetSets: 8, recovery: "91%", strength: "Good", last: "3d ago" },
};

const MUSCLE_FALLBACK_LOGS = {
  chest: [{ ex: "Barbell Bench Press", detail: "4 × 6 @ 82.5 kg", date: "Recent" }, { ex: "Incline DB Press", detail: "4 × 10 @ 30 kg", date: "Recent" }],
  shoulders: [{ ex: "Overhead Press", detail: "4 × 8 @ 50 kg", date: "Recent" }, { ex: "Lateral Raises", detail: "4 × 15 @ 12 kg", date: "Recent" }],
  biceps: [{ ex: "EZ-Bar Curl", detail: "4 × 12 @ 27.5 kg", date: "Recent" }],
  core: [{ ex: "Hanging Leg Raises", detail: "3 × 12 BW", date: "Recent" }],
  quads: [{ ex: "Back Squat", detail: "5 × 5 @ 110 kg", date: "Recent" }, { ex: "Walking Lunges", detail: "4 × 12 @ 20 kg", date: "Recent" }],
  upperback: [{ ex: "Barbell Row", detail: "4 × 8 @ 75 kg", date: "Recent" }, { ex: "Face Pulls", detail: "4 × 15 @ 22.5 kg", date: "Recent" }],
  lats: [{ ex: "Weighted Pull-Ups", detail: "4 × 8 @ +10 kg", date: "Recent" }, { ex: "Lat Pulldown", detail: "4 × 12 @ 60 kg", date: "Recent" }],
  triceps: [{ ex: "Rope Pushdown", detail: "4 × 14 @ 25 kg", date: "Recent" }],
  glutes: [{ ex: "Romanian Deadlift", detail: "4 × 8 @ 95 kg", date: "Recent" }],
  hamstrings: [{ ex: "Seated Leg Curl", detail: "4 × 12 @ 45 kg", date: "Recent" }],
  calves: [{ ex: "Standing Calf Raise", detail: "6 × 15 @ 60 kg", date: "Recent" }],
};

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function loadStore() {
  try {
    const raw = localStorage.getItem(EXTRAS_KEY);
    if (!raw) return null;
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function ratioPinPercent(ratio) {
  if (!ratio || Number.isNaN(Number(ratio))) return 50;
  // Map 0.6 -> 0%, 1.0 -> 50%, 1.4 -> 100%
  return Math.max(4, Math.min(96, ((Number(ratio) - 0.6) / 0.8) * 100));
}

export function initExtras(ctx) {
  const saved = loadStore() || {};
  const local = {
    meals: Array.isArray(saved.meals) ? saved.meals : DEFAULT_MEALS.map((m) => ({ ...m })),
    reminders: Array.isArray(saved.reminders) ? saved.reminders : DEFAULT_REMINDERS.map((r) => ({ ...r })),
    welcomeDismissed: Boolean(saved.welcomeDismissed),
    macroTargets: { kcal: 2520, protein: 144, carbs: 295, fats: 75 },
    alertsSnoozed: false,
    currentMuscleKey: "chest",
    muscleComputed: {},
    charts: {},
  };

  const persist = () => {
    try {
      localStorage.setItem(
        EXTRAS_KEY,
        JSON.stringify({
          meals: local.meals,
          reminders: local.reminders,
          welcomeDismissed: local.welcomeDismissed,
        })
      );
    } catch {
      // ignore storage quota errors
    }
  };

  const destroyLocalChart = (key) => {
    if (local.charts[key]) {
      local.charts[key].destroy();
      delete local.charts[key];
    }
  };

  const closeExtraOverlays = () => {
    ["guide-modal", "guide-backdrop", "invite-modal", "invite-backdrop", "alerts-drawer", "alerts-backdrop"].forEach((id) => {
      document.getElementById(id)?.classList.add("hidden");
    });
  };

  // --- Muscle Map (wired to real strength analytics when available) ---
  function computeMuscleStates(strengthData) {
    const volByGroup = new Map();
    if (strengthData && Array.isArray(strengthData.muscle_volumes)) {
      strengthData.muscle_volumes.forEach((m) => {
        volByGroup.set(String(m.muscle_group).toLowerCase(), Number(m.volume_kg || 0));
      });
    }
    const result = {};
    Object.entries(MUSCLE_CATALOG).forEach(([key, meta]) => {
      let matchedVol = 0;
      meta.aliases.forEach((al) => {
        if (volByGroup.has(al)) matchedVol = Math.max(matchedVol, volByGroup.get(al));
      });
      if (volByGroup.size > 0) {
        const pct = Math.min(100, Math.round((matchedVol / Math.max(1, meta.targetVol)) * 100));
        const status = pct >= 85 ? "strong" : pct >= 55 ? "moderate" : "weak";
        const label = status === "strong" ? "STRONG" : status === "moderate" ? "NEEDS WORK" : "WEAK // PRIORITY";
        result[key] = {
          ...meta,
          status,
          label,
          pct,
          volumeKg: Math.round(matchedVol),
          usingReal: true,
        };
      } else {
        const pct = Math.min(100, Math.round((meta.defaultSets / meta.targetSets) * 100));
        const status = pct >= 90 ? "strong" : pct >= 60 ? "moderate" : "weak";
        const label = status === "strong" ? "STRONG" : status === "moderate" ? "NEEDS WORK" : "WEAK // PRIORITY";
        result[key] = { ...meta, status, label, pct, volumeKg: null, usingReal: false };
      }
    });
    local.muscleComputed = result;
    document.querySelectorAll(".muscle-zone").forEach((el) => {
      const m = result[el.dataset.muscle];
      if (m) el.setAttribute("data-status", m.status);
    });
  }

  function renderMuscleReadout(key) {
    const m = local.muscleComputed[key];
    const nameEl = document.getElementById("m-name");
    if (!m || !nameEl) return;
    local.currentMuscleKey = key;
    document.querySelectorAll(".muscle-zone").forEach((z) => z.classList.toggle("active", z.dataset.muscle === key));
    nameEl.textContent = m.name;
    const pill = document.getElementById("m-status");
    pill.textContent = m.label;
    pill.className = `pill ${m.status}`;

    const setsEl = document.getElementById("m-sets");
    const bar = document.getElementById("m-bar");
    const remEl = document.getElementById("m-remaining");
    const colorMap = { strong: "var(--sky)", moderate: "var(--amber)", weak: "var(--emerald)" };
    if (m.usingReal && m.volumeKg !== null) {
      setsEl.textContent = `${m.volumeKg.toLocaleString()} / ${m.targetVol.toLocaleString()} kg`;
      remEl.textContent =
        m.pct >= 100
          ? "Volume target met for this window — maintain or recover."
          : `${Math.max(0, m.targetVol - m.volumeKg).toLocaleString()} kg more weighted volume to hit target.`;
    } else {
      setsEl.textContent = `${m.defaultSets} / ${m.targetSets} sets`;
      const rem = Math.max(0, m.targetSets - m.defaultSets);
      remEl.textContent = rem === 0 ? "Target met for this week." : `${rem} more set(s) to hit your weekly target.`;
    }
    bar.style.width = `${m.pct}%`;
    bar.style.background = colorMap[m.status];
    document.getElementById("m-recovery").textContent = m.recovery;
    document.getElementById("m-strength").textContent = m.pct >= 85 ? "High" : m.pct >= 55 ? "Good" : "Low Vol";
    document.getElementById("m-last").textContent = m.last;

    const logs = MUSCLE_FALLBACK_LOGS[key] || [];
    document.getElementById("m-logs").innerHTML = logs
      .map(
        (l) => `
        <div class="muscle-log-item">
          <div><div style="font-weight:600">${escapeHtml(l.ex)}</div><div class="muscle-log-date">${escapeHtml(l.detail)}</div></div>
          <span class="muscle-log-date">${escapeHtml(l.date)}</span>
        </div>`
      )
      .join("");
    document.getElementById("m-log-btn").textContent = `+ Log ${m.name} Set`;
  }

  // --- Ratio balance markers & Strength / PRs tab ---
  function updateRatioBars(strengthData) {
    const pp = strengthData?.push_pull_ratio;
    const ul = strengthData?.upper_lower_ratio;
    document.querySelectorAll("[data-ratio-pin='pp']").forEach((el) => {
      el.style.left = `${ratioPinPercent(pp)}%`;
    });
    document.querySelectorAll("[data-ratio-pin='ul']").forEach((el) => {
      el.style.left = `${ratioPinPercent(ul)}%`;
    });
  }

  function renderStrengthTab(strengthData, chartsData) {
    updateRatioBars(strengthData);
    const volEl = document.getElementById("pr-str-vol");
    if (!volEl) return;
    volEl.textContent = `${Math.round(strengthData?.total_volume_kg || 0).toLocaleString()} kg`;
    document.getElementById("pr-str-sets").textContent = `${strengthData?.total_sets || 0}`;
    document.getElementById("pr-str-pp").textContent = strengthData?.push_pull_ratio ? strengthData.push_pull_ratio.toFixed(2) : "—";
    document.getElementById("pr-str-ul").textContent = strengthData?.upper_lower_ratio ? strengthData.upper_lower_ratio.toFixed(2) : "—";

    const exSelect = document.getElementById("pr-exercise-select");
    const exercises = strengthData?.exercises || [];
    if (exSelect) {
      const prev = exSelect.value;
      exSelect.innerHTML = exercises.length
        ? exercises.map((ex) => `<option value="${escapeHtml(ex)}">${escapeHtml(ex)}</option>`).join("")
        : `<option value="">No lifts logged</option>`;
      const chosen = exercises.includes(prev) ? prev : exercises[0];
      if (chosen) {
        exSelect.value = chosen;
        renderPrE1rmChart(chosen, (strengthData.e1rm_series || {})[chosen] || []);
      }
    }
    renderPrMuscleChart(strengthData?.muscle_volumes || []);

    const tbody = document.getElementById("pr-board-tbody");
    if (tbody) {
      const rows = [];
      (strengthData?.exercises || []).slice(0, 5).forEach((ex) => {
        const pts = (strengthData.e1rm_series || {})[ex] || [];
        if (!pts.length) return;
        const best = pts.reduce((a, b) => (b.e1rm_kg >= a.e1rm_kg ? b : a));
        const delta = pts.length > 1 ? best.e1rm_kg - pts[0].e1rm_kg : 0;
        rows.push(
          `<tr><td style="font-weight:700">${escapeHtml(ex)} (e1RM)</td><td><span class="pill">Strength</span></td><td class="mono">${best.e1rm_kg.toFixed(1)} kg</td><td class="mono">${escapeHtml(best.date)}</td><td class="mono" style="color:var(--emerald)">${delta >= 0 ? "+" : ""}${delta.toFixed(1)} kg</td></tr>`
        );
      });
      (chartsData?.personal_records || []).forEach((pr) => {
        rows.push(
          `<tr><td style="font-weight:700">${escapeHtml(pr.label)}</td><td><span class="pill">${pr.estimated ? "Est." : "Benchmark"}</span></td><td class="mono">${escapeHtml(pr.value)}</td><td class="mono">${escapeHtml(pr.date)}</td><td class="mono" style="color:var(--sky)">${pr.estimated ? "est." : "Recorded"}</td></tr>`
        );
      });
      tbody.innerHTML = rows.length
        ? rows.join("")
        : `<tr><td colspan="5" style="text-align:center;color:var(--muted);padding:18px">No records yet — log a workout to populate your PR board.</td></tr>`;
    }
  }

  function renderPrE1rmChart(exerciseName, points) {
    destroyLocalChart("chart-pr-e1rm");
    const el = document.getElementById("chart-pr-e1rm");
    if (!el || !window.Chart || !points.length) return;
    local.charts["chart-pr-e1rm"] = new Chart(el, {
      type: "line",
      data: {
        labels: points.map((p) => p.date.slice(5)),
        datasets: [
          {
            label: `${exerciseName} e1RM (kg)`,
            data: points.map((p) => p.e1rm_kg),
            borderColor: cssVar("--emerald"),
            backgroundColor: `${cssVar("--emerald")}24`,
            fill: true,
            tension: 0.3,
            pointRadius: 3,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: cssVar("--muted"), maxTicksLimit: 8 }, grid: { display: false } },
          y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border-subtle") } },
        },
      },
    });
  }

  function renderPrMuscleChart(muscleVolumes) {
    destroyLocalChart("chart-pr-muscle");
    const el = document.getElementById("chart-pr-muscle");
    if (!el || !window.Chart || !muscleVolumes.length) return;
    const top = muscleVolumes.slice(0, 6);
    local.charts["chart-pr-muscle"] = new Chart(el, {
      type: "bar",
      data: {
        labels: top.map((m) => m.muscle_group.charAt(0).toUpperCase() + m.muscle_group.slice(1)),
        datasets: [{ label: "kg", data: top.map((m) => m.volume_kg), backgroundColor: cssVar("--sky"), borderRadius: 4 }],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border-subtle") }, beginAtZero: true },
          y: { ticks: { color: cssVar("--text") }, grid: { display: false } },
        },
      },
    });
  }

  // --- Recovery & Readiness Tab ---
  function updateReadinessScore() {
    const scoreEl = document.getElementById("readiness-score");
    const badgeEl = document.getElementById("readiness-badge");
    if (!scoreEl || !badgeEl) return;
    const legs = Number(document.getElementById("sore-legs")?.value || 3);
    const upper = Number(document.getElementById("sore-upper")?.value || 2);
    const fatigue = Number(document.getElementById("sore-fatigue")?.value || 3);
    document.getElementById("sore-legs-val").textContent = `${legs} / 10`;
    document.getElementById("sore-upper-val").textContent = `${upper} / 10`;
    document.getElementById("sore-fatigue-val").textContent = `${fatigue} / 10`;

    const tsb = Number(ctx.getState().lastOverview?.form?.tsb ?? 0);
    const tsbAdjust = Math.max(-18, Math.min(10, Math.round(tsb * 0.6)));
    const score = Math.max(20, Math.min(100, Math.round(96 + tsbAdjust - (legs + upper + fatigue) * 2.1)));
    scoreEl.textContent = `${score} / 100`;
    if (score >= 75) {
      scoreEl.style.color = "var(--emerald)";
      badgeEl.style.color = "var(--emerald)";
      badgeEl.textContent = "GO HARD // Primed";
    } else if (score >= 55) {
      scoreEl.style.color = "var(--amber)";
      badgeEl.style.color = "var(--amber)";
      badgeEl.textContent = "EASY // Active Recovery";
    } else {
      scoreEl.style.color = "var(--coral)";
      badgeEl.style.color = "var(--coral)";
      badgeEl.textContent = "REST // High Fatigue";
    }
  }

  function renderRecoveryChart() {
    destroyLocalChart("chart-hrv");
    const el = document.getElementById("chart-hrv");
    if (!el || !window.Chart) return;
    local.charts["chart-hrv"] = new Chart(el, {
      type: "line",
      data: {
        labels: ["Wed", "Thu", "Fri", "Sat", "Sun", "Mon", "Tue"],
        datasets: [
          { label: "HRV (ms)", data: [61, 63, 59, 66, 65, 67, 68], borderColor: cssVar("--emerald"), tension: 0.3 },
          { label: "RHR (bpm)", data: [54, 53, 55, 52, 52, 51, 51], borderColor: cssVar("--coral"), tension: 0.3 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { labels: { color: cssVar("--text") } } },
        scales: {
          x: { ticks: { color: cssVar("--muted") }, grid: { display: false } },
          y: { ticks: { color: cssVar("--muted") }, grid: { color: cssVar("--border-subtle") } },
        },
      },
    });
  }

  // --- Diet & Meal Plan Tab ---
  function calcDietTargets() {
    const w = Math.max(35, Number(document.getElementById("diet-weight")?.value || 72));
    const goal = document.getElementById("diet-goal")?.value || "maintain";
    const routine = document.getElementById("diet-routine")?.value || "moderate";
    const mult = routine === "rest" ? 29 : routine === "hybrid" ? 37 : 34;
    const delta = goal === "cut" ? -400 : goal === "bulk" ? 300 : 0;
    const kcal = Math.round(w * mult + delta);
    const protein = Math.round(w * (goal === "cut" ? 2.2 : 2.0));
    const fats = Math.round((kcal * 0.27) / 9);
    const carbs = Math.max(80, Math.round((kcal - protein * 4 - fats * 9) / 4));
    const water = (w * 0.044 + (routine === "hybrid" ? 0.5 : 0.2)).toFixed(1);
    const targetEl = document.getElementById("diet-kcal-target");
    if (!targetEl) return;
    targetEl.textContent = `${kcal.toLocaleString()} kcal / day`;
    document.getElementById("macro-protein").textContent = `${protein} g`;
    document.getElementById("macro-carbs").textContent = `${carbs} g`;
    document.getElementById("macro-fats").textContent = `${fats} g`;
    document.getElementById("macro-water").textContent = `${water} L`;
    local.macroTargets = { kcal, protein, carbs, fats };
    updateMacroBars();
    renderDailyAlerts();
  }

  function updateMacroBars() {
    const totalP = local.meals.reduce((s, m) => s + (m.p || 0), 0);
    const totalC = local.meals.reduce((s, m) => s + (m.c || 0), 0);
    const totalKcal = local.meals.reduce((s, m) => s + (m.kcal || 0), 0);
    const estFat = Math.max(0, Math.round((totalKcal - totalP * 4 - totalC * 4) / 9));
    const pct = (val, target) => Math.min(100, Math.max(0, Math.round((val / Math.max(1, target)) * 100)));
    const bp = document.getElementById("bar-protein");
    const bc = document.getElementById("bar-carbs");
    const bf = document.getElementById("bar-fats");
    if (bp) bp.style.width = `${pct(totalP, local.macroTargets.protein)}%`;
    if (bc) bc.style.width = `${pct(totalC, local.macroTargets.carbs)}%`;
    if (bf) bf.style.width = `${pct(estFat, local.macroTargets.fats)}%`;
  }

  function renderMeals() {
    const list = document.getElementById("meal-list");
    const meta = document.getElementById("diet-consumed-meta");
    if (!list) return;
    const totalKcal = local.meals.reduce((s, m) => s + m.kcal, 0);
    const totalP = local.meals.reduce((s, m) => s + (m.p || 0), 0);
    if (meta) {
      meta.textContent = `${totalKcal.toLocaleString()} / ${local.macroTargets.kcal.toLocaleString()} kcal • ${totalP}g P`;
      meta.style.color = totalKcal > local.macroTargets.kcal ? "var(--emerald)" : "var(--muted)";
    }
    list.innerHTML = local.meals
      .map(
        (m) => `
        <div class="meal-row">
          <div>
            <div class="panel-meta">${escapeHtml(m.slot.toUpperCase())}</div>
            <div style="font-weight:600;font-size:13px">${escapeHtml(m.name)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:10px">
            <div class="mono" style="font-size:12px;text-align:right">
              <div style="color:var(--emerald);font-weight:700">${m.kcal} kcal</div>
              <div style="color:var(--muted);font-size:10px">${m.p || 0}g P / ${m.c || 0}g C</div>
            </div>
            <button class="btn btn-sm" type="button" data-del-meal="${m.id}" aria-label="Remove meal">×</button>
          </div>
        </div>`
      )
      .join("");
    updateMacroBars();
    renderDailyAlerts();
  }

  // --- Daily Alerts & Reminders Drawer ---
  function getIncompleteTargets() {
    const items = [];
    const now = new Date();
    const todayIso = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const completed = ctx.getState().lastOverview?.week_completed || {};
    if (!(completed[todayIso] || []).length) {
      items.push({ title: "Today's workout not logged yet", detail: "Log your planned session to keep your streak", action: "log", btnLabel: "+ Log it" });
    }
    const totalP = local.meals.reduce((s, m) => s + (m.p || 0), 0);
    const remP = local.macroTargets.protein - totalP;
    if (remP > 5) {
      items.push({ title: `${remP}g protein remaining`, detail: `${totalP}g / ${local.macroTargets.protein}g logged today`, action: "diet", btnLabel: "Open Diet" });
    }
    const totalKcal = local.meals.reduce((s, m) => s + (m.kcal || 0), 0);
    const remKcal = local.macroTargets.kcal - totalKcal;
    if (remKcal > 150) {
      items.push({ title: `${remKcal.toLocaleString()} kcal remaining`, detail: `${totalKcal.toLocaleString()} / ${local.macroTargets.kcal.toLocaleString()} kcal logged`, action: "diet", btnLabel: "Add Meal" });
    }
    return items;
  }

  function renderDailyAlerts() {
    const incomplete = getIncompleteTargets();
    const badge = document.getElementById("alert-count-badge");
    const pill = document.getElementById("incomplete-targets-pill");
    const list = document.getElementById("incomplete-targets-list");
    const strip = document.getElementById("target-alert-strip");
    const stripText = document.getElementById("target-alert-text");

    if (badge) {
      badge.textContent = String(incomplete.length);
      badge.classList.toggle("hidden", incomplete.length === 0);
    }
    if (pill) pill.textContent = incomplete.length ? `${incomplete.length} left` : "All clear";
    if (strip && stripText) {
      if (incomplete.length && !local.alertsSnoozed) {
        stripText.textContent = incomplete.map((i) => i.title).join(" • ");
        strip.classList.remove("hidden");
      } else {
        strip.classList.add("hidden");
      }
    }
    if (list) {
      list.innerHTML = incomplete.length
        ? incomplete
            .map(
              (item) => `
              <div class="reminder-card">
                <div>
                  <div style="font-weight:700;font-size:12.5px">${escapeHtml(item.title)}</div>
                  <div class="panel-meta">${escapeHtml(item.detail)}</div>
                </div>
                <button class="btn btn-primary btn-sm" type="button" data-alert-action="${item.action}">${escapeHtml(item.btnLabel)}</button>
              </div>`
            )
            .join("")
        : `<div class="panel-meta" style="color:var(--emerald)">All daily workout &amp; nutrition targets are complete!</div>`;
    }
    const remList = document.getElementById("reminders-list");
    if (remList) {
      remList.innerHTML = local.reminders.length
        ? local.reminders
            .map(
              (r) => `
              <div class="reminder-card">
                <div>
                  <div class="panel-meta">${escapeHtml(r.time)} // ${escapeHtml(r.category.toUpperCase())}</div>
                  <div style="font-weight:600;font-size:12.5px">${escapeHtml(r.title)}</div>
                </div>
                <div style="display:flex;align-items:center;gap:6px">
                  <button class="switch-btn ${r.enabled ? "on" : ""}" type="button" data-toggle-rem="${r.id}">${r.enabled ? "ON" : "OFF"}</button>
                  <button class="btn btn-sm" type="button" data-del-rem="${r.id}" aria-label="Delete reminder">×</button>
                </div>
              </div>`
            )
            .join("")
        : `<div class="panel-meta">No custom reminders set yet.</div>`;
    }
  }

  // --- Event bindings ---
  if (local.welcomeDismissed) document.getElementById("welcome-banner")?.classList.add("hidden");

  document.querySelectorAll(".muscle-zone").forEach((z) => {
    z.addEventListener("click", () => renderMuscleReadout(z.dataset.muscle));
  });
  document.getElementById("m-log-btn")?.addEventListener("click", () => {
    const m = local.muscleComputed[local.currentMuscleKey];
    ctx.openLogModalForMuscle(m ? `${m.name} Training` : "Strength Session");
  });

  document.getElementById("pr-exercise-select")?.addEventListener("change", (e) => {
    const ex = e.target.value;
    const series = ctx.getState().lastStrength?.e1rm_series || {};
    if (ex && series[ex]) renderPrE1rmChart(ex, series[ex]);
  });

  ["sore-legs", "sore-upper", "sore-fatigue"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", updateReadinessScore);
  });

  document.getElementById("diet-calc-btn")?.addEventListener("click", () => {
    calcDietTargets();
    ctx.showToast("Macro targets updated");
  });
  document.querySelectorAll("[data-meal-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.mealPreset === "veg-cut") {
        local.meals = [
          { id: 101, slot: "Breakfast", name: "Tofu Scramble & Multigrain Toast", kcal: 380, p: 28, c: 34 },
          { id: 102, slot: "Lunch", name: "Low-Fat Paneer & Quinoa Bowl", kcal: 520, p: 38, c: 46 },
          { id: 103, slot: "Snack", name: "Greek Yogurt, Chia & Berries", kcal: 220, p: 18, c: 22 },
          { id: 104, slot: "Dinner", name: "Dal Tadka, Soya Chunks & Salad", kcal: 490, p: 36, c: 52 },
        ];
        ctx.showToast("Loaded Vegetarian Cut preset");
      } else {
        local.meals = [
          { id: 201, slot: "Breakfast", name: "Oats, Banana, Peanut Butter & Whey", kcal: 620, p: 42, c: 76 },
          { id: 202, slot: "Lunch", name: "Grilled Chicken / Paneer Rice Bowl", kcal: 760, p: 52, c: 88 },
          { id: 203, slot: "Pre/Post Workout", name: "Sourdough, Honey & Whey Shake", kcal: 390, p: 30, c: 56 },
          { id: 204, slot: "Dinner", name: "Eggs / Paneer Bhurji & Sweet Potato", kcal: 580, p: 38, c: 60 },
        ];
        ctx.showToast("Loaded High-Protein Hybrid preset");
      }
      persist();
      renderMeals();
    });
  });
  document.getElementById("meal-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const name = document.getElementById("meal-name").value.trim();
    const slot = document.getElementById("meal-slot").value;
    const kcal = Number(document.getElementById("meal-kcal").value || 0);
    const p = Number(document.getElementById("meal-p").value || 0);
    const c = Number(document.getElementById("meal-c").value || 0);
    if (!name || !kcal) return;
    local.meals.push({ id: Date.now(), slot, name, kcal, p, c });
    e.target.reset();
    persist();
    renderMeals();
    ctx.showToast(`Added ${name}`);
  });
  document.getElementById("meal-list")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-del-meal]");
    if (!btn) return;
    local.meals = local.meals.filter((m) => String(m.id) !== btn.dataset.delMeal);
    persist();
    renderMeals();
  });

  // Guide modal
  const openGuide = () => {
    document.getElementById("guide-modal")?.classList.remove("hidden");
    document.getElementById("guide-backdrop")?.classList.remove("hidden");
  };
  ["open-guide-btn", "open-guide-topbar", "welcome-guide-btn"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", openGuide);
  });
  ["guide-close", "guide-got-it", "guide-backdrop"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", closeExtraOverlays);
  });
  document.getElementById("dismiss-welcome-btn")?.addEventListener("click", () => {
    local.welcomeDismissed = true;
    document.getElementById("welcome-banner")?.classList.add("hidden");
    persist();
  });

  // Invite modal
  const openInvite = () => {
    document.getElementById("invite-modal")?.classList.remove("hidden");
    document.getElementById("invite-backdrop")?.classList.remove("hidden");
  };
  document.getElementById("open-invite-topbar")?.addEventListener("click", openInvite);
  ["invite-close", "invite-backdrop"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", closeExtraOverlays);
  });
  document.getElementById("copy-invite-btn")?.addEventListener("click", async () => {
    const input = document.getElementById("invite-link-input");
    if (!input) return;
    try {
      await navigator.clipboard.writeText(input.value);
    } catch {
      input.select();
      document.execCommand("copy");
    }
    ctx.showToast("Invite link copied!");
  });
  document.getElementById("invite-email-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const email = document.getElementById("invite-email-input")?.value.trim();
    if (!email) return;
    e.target.reset();
    closeExtraOverlays();
    ctx.showToast(`Invite prepared for ${email}`);
  });

  // Alerts drawer
  const openAlerts = () => {
    renderDailyAlerts();
    document.getElementById("alerts-drawer")?.classList.remove("hidden");
    document.getElementById("alerts-backdrop")?.classList.remove("hidden");
  };
  document.getElementById("open-alerts-topbar")?.addEventListener("click", openAlerts);
  document.getElementById("strip-open-alerts-btn")?.addEventListener("click", openAlerts);
  document.getElementById("strip-dismiss-btn")?.addEventListener("click", () => {
    local.alertsSnoozed = true;
    document.getElementById("target-alert-strip")?.classList.add("hidden");
    ctx.showToast("Target alerts snoozed for this session");
  });
  ["alerts-close", "alerts-backdrop"].forEach((id) => {
    document.getElementById(id)?.addEventListener("click", closeExtraOverlays);
  });
  document.getElementById("incomplete-targets-list")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-alert-action]");
    if (!btn) return;
    closeExtraOverlays();
    if (btn.dataset.alertAction === "log") ctx.openLogModal();
    if (btn.dataset.alertAction === "diet") ctx.switchTab("diet");
  });
  document.getElementById("reminder-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const title = document.getElementById("rem-title")?.value.trim();
    const time = document.getElementById("rem-time")?.value || "18:30";
    const category = document.getElementById("rem-cat")?.value || "Workout";
    if (!title) return;
    local.reminders.push({ id: Date.now(), title, time, category, enabled: true });
    e.target.reset();
    persist();
    renderDailyAlerts();
    ctx.showToast(`Reminder set for ${time}`);
  });
  document.getElementById("reminders-list")?.addEventListener("click", (e) => {
    const toggleBtn = e.target.closest("[data-toggle-rem]");
    if (toggleBtn) {
      const rem = local.reminders.find((r) => String(r.id) === toggleBtn.dataset.toggleRem);
      if (rem) rem.enabled = !rem.enabled;
      persist();
      renderDailyAlerts();
      return;
    }
    const delBtn = e.target.closest("[data-del-rem]");
    if (delBtn) {
      local.reminders = local.reminders.filter((r) => String(r.id) !== delBtn.dataset.delRem);
      persist();
      renderDailyAlerts();
    }
  });
  document.getElementById("test-alert-btn")?.addEventListener("click", () => {
    const first = local.reminders.find((r) => r.enabled);
    ctx.showToast(first ? `Reminder: ${first.title} — due at ${first.time}` : "No active reminders to preview.");
  });

  // Floating heatmap tooltip
  const hmTooltip = document.getElementById("heatmap-tooltip");
  const hmGrid = document.getElementById("heatmap-grid");
  if (hmGrid && hmTooltip) {
    hmGrid.addEventListener("mousemove", (e) => {
      const cell = e.target.closest(".heat-cell");
      if (!cell) {
        hmTooltip.classList.add("hidden");
        return;
      }
      hmTooltip.textContent = cell.getAttribute("aria-label") || cell.getAttribute("title") || "";
      hmTooltip.style.left = `${Math.min(window.innerWidth - 260, e.clientX + 12)}px`;
      hmTooltip.style.top = `${Math.max(12, e.clientY - 30)}px`;
      hmTooltip.classList.remove("hidden");
    });
    hmGrid.addEventListener("mouseleave", () => hmTooltip.classList.add("hidden"));
  }

  // Keyboard shortcuts: 1-8 switch tabs, / searches activities
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeExtraOverlays();
      return;
    }
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.metaKey || e.ctrlKey || e.altKey) return;
    const tabMap = { 1: "overview", 2: "analytics", 3: "strength", 4: "recovery", 5: "diet", 6: "coach", 7: "activities", 8: "plan" };
    if (tabMap[e.key]) {
      ctx.switchTab(tabMap[e.key]);
    } else if (e.key === "/") {
      e.preventDefault();
      ctx.switchTab("activities");
      document.getElementById("filter-search")?.focus();
    }
  });

  calcDietTargets();
  renderMeals();
  computeMuscleStates(null);
  renderMuscleReadout("chest");
  updateReadinessScore();

  return {
    closeOverlays: closeExtraOverlays,
    onDataUpdated(overview, charts, strength) {
      computeMuscleStates(strength);
      renderMuscleReadout(local.currentMuscleKey);
      renderStrengthTab(strength, charts);
      updateReadinessScore();
      renderDailyAlerts();
      if (ctx.getState().tab === "recovery") renderRecoveryChart();
    },
    onTabChange(tabName) {
      const s = ctx.getState();
      if (tabName === "strength") renderStrengthTab(s.lastStrength, s.lastCharts);
      if (tabName === "recovery") {
        renderRecoveryChart();
        updateReadinessScore();
      }
      if (tabName === "diet") {
        calcDietTargets();
        renderMeals();
      }
    },
    onThemeOrPaletteChange() {
      const s = ctx.getState();
      if (s.tab === "strength") renderStrengthTab(s.lastStrength, s.lastCharts);
      if (s.tab === "recovery") renderRecoveryChart();
    },
  };
}
