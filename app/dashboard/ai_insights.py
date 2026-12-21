"""AI Coach Panel insights generator with safety guardrails and deterministic fallback."""

from __future__ import annotations

import logging
import time

from pydantic import BaseModel

from app.clients.gemini import GeminiClient

logger = logging.getLogger(__name__)


class DashboardInsightsOutput(BaseModel):
    headline: str
    went_well: list[str]
    watch_out: list[str]
    recovery_advice: str
    recommended_workout_title: str
    recommended_workout_detail: str
    reasoning: str


_INSIGHTS_CACHE: dict[str, tuple[float, dict]] = {}
CACHE_TTL_SECONDS = 300.0


def _apply_safety_guardrails(
    insights: dict,
    *,
    tsb: float,
    acwr: float | None,
    today_plan: dict | None = None,
) -> dict:
    """Enforce conservative recovery guidance whenever acute fatigue spikes."""
    if tsb < -25.0 or (acwr is not None and acwr > 1.5):
        planned_note = (
            f" (overriding your planned '{today_plan['title']}' session)"
            if today_plan and today_plan.get("sport_type", "").lower() != "rest"
            else ""
        )
        insights["guardrail_triggered"] = True
        insights["watch_out"] = [
            f"High fatigue detected (TSB {tsb:+.1f}"
            + (f", ACWR {acwr:.2f}" if acwr is not None else "")
            + f"). Prioritize recovery before adding intensity{planned_note}.",
            *insights.get("watch_out", [])[:2],
        ]
        insights["recommended_workout_title"] = "Rest Day or 25–30 min Easy Walk / Z1 Spin"
        insights["recommended_workout_detail"] = "Keep HR below 65% HRmax; add 10 min light mobility work."
        insights["reasoning"] = (
            "Safety guardrail: Fatigue exceeds sustainable threshold (TSB < -25 or ACWR > 1.5). "
            "Taking a recovery day protects against overtraining and injury."
        )
        insights["recovery_advice"] = (
            "Aim for 8+ hours of sleep, hydrate well, and postpone hard intervals until TSB climbs back above -15."
        )
    else:
        insights["guardrail_triggered"] = False
    return insights


def _deterministic_insights(
    *,
    weekly_distance_km: float,
    weekly_goal_km: float,
    sessions_7d: int,
    total_volume_kg_7d: float,
    tsb: float,
    form_zone: str,
    acwr: float | None,
    today_plan: dict | None = None,
) -> dict:
    pct_goal = int(round((weekly_distance_km / weekly_goal_km) * 100)) if weekly_goal_km > 0 else 0
    went_well = [
        f"Logged {sessions_7d} session(s) over the last 7 days with {weekly_distance_km:.1f} km endurance volume.",
    ]
    if weekly_goal_km > 0:
        went_well.append(f"Reached {pct_goal}% of your {weekly_goal_km:.0f} km weekly distance target.")
    if total_volume_kg_7d > 0:
        went_well.append(f"Added {total_volume_kg_7d:,.0f} kg of lifting volume supporting strength resilience.")

    watch_out = [
        f"Current training form is **{form_zone.title()}** (TSB `{tsb:+.1f}`).",
    ]
    if acwr is not None and acwr > 1.3:
        watch_out.append(f"ACWR is `{acwr:.2f}` — avoid jumping weekly distance by more than 10%.")
    elif weekly_distance_km < weekly_goal_km * 0.6 and weekly_goal_km > 0:
        watch_out.append("Weekly running volume is behind target — spread easy km across two short runs.")

    if today_plan and today_plan.get("title"):
        rec_title = f"Planned Today: {today_plan['title']}"
        rec_detail = today_plan.get("notes") or f"Scheduled {today_plan.get('sport_type', 'workout')} session from your plan."
        reasoning = f"Aligned with your saved weekly plan ({today_plan.get('day_name', 'Today')}) at {form_zone.title()} form (TSB {tsb:+.1f})."
    elif tsb > 15:
        rec_title = "Threshold Intervals — 4 × 1 km (or Tempo 35 min)"
        rec_detail = "10 min easy warm-up → 4 × 1 km at Z4 with 2 min jog recovery → 10 min cool-down."
        reasoning = f"You are Fresh (TSB {tsb:+.1f}) — an ideal window for a high-quality stimulus."
    elif tsb >= -10:
        rec_title = "Easy Aerobic Run — 7–9 km (Zone 2)"
        rec_detail = "Hold conversational effort in Z2, smooth cadence (172–182 spm), optional 4 × 15s strides."
        reasoning = f"Form is Optimal (TSB {tsb:+.1f}) — build aerobic base consistently without excess fatigue."
    else:
        rec_title = "Recovery Run / Mobility — 30 min Easy Z1–Z2"
        rec_detail = "Keep effort strictly relaxed; swap for full rest if legs feel heavy."
        reasoning = f"Fatigue is elevated (TSB {tsb:+.1f}) — absorb recent training before the next hard session."

    return {
        "source": "deterministic",
        "headline": f"Form is {form_zone.title()} — {weekly_distance_km:.1f} km & {sessions_7d} sessions this week",
        "went_well": went_well,
        "watch_out": watch_out,
        "recovery_advice": "Keep easy days genuinely easy (Z1–Z2), prioritize sleep, and refuel with protein + carbs within 60 min post-session.",
        "recommended_workout_title": rec_title,
        "recommended_workout_detail": rec_detail,
        "reasoning": reasoning,
    }


def generate_dashboard_insights(
    *,
    cache_key: str,
    weekly_distance_km: float,
    weekly_goal_km: float,
    sessions_7d: int,
    total_volume_kg_7d: float,
    tsb: float,
    form_zone: str,
    acwr: float | None,
    training_goal: str,
    today_plan: dict | None = None,
    gemini: GeminiClient | None = None,
    model: str | None = None,
    llm_enabled: bool = False,
) -> dict:
    """Return cached AI weekly insights with safety guardrails and deterministic fallback."""
    now = time.time()
    cached = _INSIGHTS_CACHE.get(cache_key)
    if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
        return cached[1]

    plan_line = (
        f"Athlete's Planned Workout Today: {today_plan['title']} ({today_plan.get('sport_type', '')}) — {today_plan.get('notes', '')}\n"
        if today_plan
        else ""
    )
    result: dict | None = None
    if llm_enabled and gemini is not None and model:
        prompt = (
            "You are VayuFit, an evidence-based endurance & strength coach.\n"
            "Summarize this athlete's last 7 days concisely without inventing any numbers.\n"
            f"Goal: {training_goal}\n"
            f"{plan_line}"
            f"7d Distance: {weekly_distance_km:.1f} km (Target: {weekly_goal_km:.1f} km)\n"
            f"7d Sessions: {sessions_7d}\n"
            f"7d Strength Volume: {total_volume_kg_7d:.0f} kg\n"
            f"Current Form (TSB): {tsb:+.1f} ({form_zone})\n"
            f"ACWR: {acwr if acwr is not None else 'n/a'}\n"
            "Return safe, actionable advice in structured JSON matching DashboardInsightsOutput."
        )
        try:
            parsed = gemini.generate_structured(
                model=model,
                prompt=prompt,
                response_schema=DashboardInsightsOutput,
                max_retries=1,
            )
            result = {"source": "gemini", **parsed.model_dump()}
        except Exception:
            logger.warning("Dashboard AI insights unavailable; serving deterministic coaching summary.")

    if result is None:
        result = _deterministic_insights(
            weekly_distance_km=weekly_distance_km,
            weekly_goal_km=weekly_goal_km,
            sessions_7d=sessions_7d,
            total_volume_kg_7d=total_volume_kg_7d,
            tsb=tsb,
            form_zone=form_zone,
            acwr=acwr,
            today_plan=today_plan,
        )

    result = _apply_safety_guardrails(result, tsb=tsb, acwr=acwr, today_plan=today_plan)
    _INSIGHTS_CACHE[cache_key] = (now, result)
    return result


def invalidate_insights_cache() -> None:
    _INSIGHTS_CACHE.clear()


class DashboardChatReply(BaseModel):
    reply: str


def _deterministic_chat_reply(message: str, context: dict) -> str:
    """Grounded, context-aware coaching reply when Gemini is unavailable."""
    text = message.lower()
    form = context.get("form", {})
    goals = context.get("goals", {})
    kpis = context.get("kpis", {})
    today_plan = context.get("today_plan")
    prs = context.get("top_prs", [])

    tsb = float(form.get("tsb", 0.0))
    zone = str(form.get("zone", "optimal"))
    ctl = float(form.get("ctl", 0.0))
    atl = float(form.get("atl", 0.0))
    dist_7d = float(goals.get("weekly_distance_done_km", 0.0))
    goal_km = float(goals.get("weekly_distance_goal_km", 40.0))
    sessions_7d = int(kpis.get("activity_count", {}).get("value", 0))

    if tsb < -25.0 and any(w in text for w in ("interval", "hard", "tempo", "push", "today", "workout")):
        return (
            f"Your form is **Overtrained** (TSB `{tsb:+.1f}`), so I'd skip hard work today. "
            "Take a **rest day or 25 min easy walk / Z1 spin**, prioritize sleep, and re-check tomorrow."
        )

    inline_chart = context.get("inline_chart")
    if isinstance(inline_chart, dict):
        ctype = inline_chart.get("type")
        ctitle = str(inline_chart.get("title") or "")
        labels = inline_chart.get("labels") or []
        values = inline_chart.get("values") or []
        if ctype == "doughnut" and labels and values:
            total_min = sum(float(v) for v in values)
            top_idx = max(range(len(values)), key=lambda i: float(values[i]))
            top_label = labels[top_idx]
            top_val = float(values[top_idx])
            top_pct = int(round(top_val / total_min * 100)) if total_min > 0 else 0
            breakdown = ", ".join(f"{lbl}: `{v:.0f}m`" for lbl, v in zip(labels, values, strict=False))
            return (
                f"Here is your **Heart-Rate Zone** breakdown ({total_min:.0f} total min logged): {breakdown}. "
                f"Most of your work is in **{top_label}** (`{top_pct}%`)."
            )
        if ctype == "line" and labels and values:
            first_v = float(values[0])
            last_v = float(values[-1])
            best_v = max(float(v) for v in values)
            delta = last_v - first_v
            sign = "+" if delta >= 0 else ""
            unit = inline_chart.get("unit") or "kg"
            return (
                f"Showing **{ctitle}**: latest `{last_v:.1f} {unit}` "
                f"(peak `{best_v:.1f} {unit}`, change `{sign}{delta:.1f} {unit}` across `{len(values)}` sessions)."
            )
        if ctype == "bar" and "muscle" in ctitle.lower() and labels and values:
            ss = context.get("strength_summary") or {}
            pp = ss.get("push_pull_ratio")
            ul = ss.get("upper_lower_ratio")
            ratio_parts = []
            if pp is not None:
                ratio_parts.append(f"Push/Pull `{pp:.2f}`")
            if ul is not None:
                ratio_parts.append(f"Upper/Lower `{ul:.2f}`")
            ratio_str = f" Balance ratios: {', '.join(ratio_parts)}." if ratio_parts else ""
            top_str = ", ".join(f"**{lbl}** (`{float(v):,.0f} kg`)" for lbl, v in zip(labels[:3], values[:3], strict=False))
            return f"Your top muscle groups by weighted volume: {top_str}.{ratio_str}"

    if any(w in text for w in ("fatigue", "tired", "rest", "recover", "form", "tsb", "load", "overtrain")):
        advice = (
            "ease back with an easy Z1–Z2 session or rest"
            if tsb < -10
            else ("you're well recovered for quality work" if tsb > 15 else "you're in the optimal training zone")
        )
        return (
            f"Right now your **Fitness (CTL)** is `{ctl:.1f}`, **Fatigue (ATL)** is `{atl:.1f}`, "
            f"and **Form (TSB)** is `{tsb:+.1f}` (**{zone.title()}**). That means {advice}."
        )

    if any(w in text for w in ("today", "plan", "schedule", "do now", "next workout", "what should")):
        if today_plan:
            return (
                f"On your plan for **{today_plan.get('day_name', 'Today')}**: "
                f"**{today_plan.get('title')}** ({today_plan.get('sport_type')}). "
                f"{today_plan.get('notes') or 'Keep effort controlled and warm up thoroughly.'} "
                f"(Current form: **{zone.title()}**, TSB `{tsb:+.1f}`.)"
            )
        return f"You don't have a session scheduled today. With TSB `{tsb:+.1f}` (**{zone.title()}**), an easy 30–40 min Z2 run or mobility session fits well."

    if any(w in text for w in ("race", "ready", "readiness", "half", "marathon", "5k", "10k", "goal", "target")):
        rname = goals.get("race_name") or "your target race"
        days = goals.get("days_to_race")
        pct = goals.get("readiness_pct", 0)
        label = goals.get("readiness_label", "")
        proj = goals.get("projected_time_s")
        proj_str = ""
        if proj:
            h, rem = divmod(int(proj), 3600)
            m, s = divmod(rem, 60)
            proj_str = f" Projected finish: `{h}:{m:02d}:{s:02d}`." if h else f" Projected finish: `{m}:{s:02d}`."
        days_str = f" ({days} days out)" if days is not None else ""
        return f"For **{rname}**{days_str}, your readiness is **{pct}% ({label})**.{proj_str} Keep hitting steady weekly volume (`{dist_7d:.1f} / {goal_km:.0f} km`)."

    if any(w in text for w in ("pr", "record", "best", "fastest", "strongest", "bench", "squat", "deadlift")):
        if prs:
            lines = ", ".join(f"**{p['label']}**: `{p['value']}`" for p in prs[:4])
            return f"Here are your top recorded milestones: {lines}."
        return "No personal records are logged yet — add a workout via **+ Log Workout** to start tracking PRs!"

    if any(w in text for w in ("week", "summary", "progress", "going", "how am i", "stats")):
        pct = int(round(dist_7d / goal_km * 100)) if goal_km > 0 else 0
        return (
            f"Over the last 7 days you logged **{sessions_7d} session(s)** and **`{dist_7d:.1f} km`** "
            f"(`{pct}%` of your `{goal_km:.0f} km` weekly goal). "
            f"Current form is **{zone.title()}** (TSB `{tsb:+.1f}`)."
        )

    return (
        f"Based on your current data (`{dist_7d:.1f}/{goal_km:.0f} km` this week, {sessions_7d} sessions, "
        f"TSB `{tsb:+.1f}` — **{zone.title()}**): stay consistent on easy days and hit your key planned session "
        "when rested. Try asking about your **week**, **fatigue/TSB**, **today's plan**, **race readiness**, or **PRs**!"
    )


def answer_dashboard_chat(
    *,
    message: str,
    history: list[dict],
    context: dict,
    gemini: GeminiClient | None = None,
    model: str | None = None,
    fallback_model: str | None = None,
    llm_enabled: bool = False,
) -> dict:
    """Answer a free-form coaching question grounded in the user's dashboard metrics."""
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FuturesTimeout

    clean_msg = message.strip()[:1000]
    turns_text = "\n".join(
        f"{str(t.get('role', 'user')).upper()}: {str(t.get('text', ''))[:400]}"
        for t in history[-8:]
        if isinstance(t, dict) and t.get("text")
    )

    if llm_enabled and gemini is not None:
        prompt = (
            "You are VayuFit, a concise, supportive, evidence-based AI fitness coach.\n"
            "Rules:\n"
            "1. Only reference numbers present in ATHLETE_CONTEXT below — never fabricate stats.\n"
            "2. Prioritize safety: recommend rest/easy recovery if TSB < -25.\n"
            "3. Keep replies tight (2–5 sentences), friendly, and formatted with simple **bold** and `code` only.\n\n"
            f"ATHLETE_CONTEXT:\n{context}\n\n"
            f"RECENT_CHAT:\n{turns_text or '(none)'}\n\n"
            f"USER_MESSAGE:\n{clean_msg}\n\n"
            "Return JSON matching DashboardChatReply (`reply`)."
        )
        # Prefer fast flash-lite model first for interactive chat, capped with a hard timeout.
        for candidate in (fallback_model, model):
            if not candidate:
                continue
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                future = pool.submit(
                    gemini.generate_structured,
                    model=candidate,
                    prompt=prompt,
                    response_schema=DashboardChatReply,
                    max_retries=0,
                )
                parsed = future.result(timeout=8.0)
                return {"reply": parsed.reply, "source": "gemini", "model": candidate}
            except FuturesTimeout:
                logger.warning("Dashboard chat model %s timed out after 8s; falling back.", candidate)
            except Exception:
                logger.warning("Dashboard chat model %s unavailable; trying fallback.", candidate)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

    return {
        "reply": _deterministic_chat_reply(clean_msg, context),
        "source": "coach_engine",
        "model": None,
    }
