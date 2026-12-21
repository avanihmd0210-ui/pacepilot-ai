"""Async worker brain (`/api/worker`) for VayuFit (pacepilot-ai).

Handles QStash-delivered payloads after verifying `Upstash-Signature`:
- `strava_activity`: fetches full activity/streams/laps, computes pure-Python
  metrics, persists idempotently, generates AI analysis (or deterministic
  fallback if LLM is disabled/capped/unavailable), renders chart, sends burst.
- `strava_deauthorized`: revokes stored tokens and notifies the owner.
- `telegram_non_owner`: polite private-bot refusal.
- `telegram_update`: slash commands, inline callbacks, and 30-min Q&A turns
  with DB-backed lookups and live chart rendering.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from typing import Any, Protocol

from app.agents.chart_agent import ChartAgent
from app.agents.conversation import ConversationAgent
from app.agents.data_agent import build_endurance_context, build_strength_context
from app.agents.endurance_analyst import EnduranceAnalystAgent
from app.agents.orchestrator import OrchestratorAgent
from app.agents.strength_analyst import StrengthAnalystAgent
from app.charts import endurance as endurance_charts
from app.charts import strength as strength_charts
from app.memory.session import SessionManager, contains_pronoun, soft_confirmation_prefix
from app.metrics.muscle_mapping import normalize_exercise_name
from app.metrics.muscle_resolver import ALLOWED_GROUPS
from app.models.agent_io import EnduranceAnalysis, OrchestratorOutput, StrengthAnalysis
from app.models.enums import FocusType
from app.models.session import EntityRef, FocusRef, LastChart, Turn
from app.models.workout import EnduranceWorkoutContext, StrengthWorkoutContext
from app.parsers.hevy_strava_description import parse_hevy_strava_description
from app.security.auth import verify_qstash_signature
from app.storage.db import Database
from app.storage.event_log import EventLog
from app.storage.exercise_history import ExerciseHistoryRepo
from app.storage.profile import ProfileRepo
from app.web.cron import compute_weekly_stats, weekly_digest_text
from app.web.types import WebResponse

logger = logging.getLogger(__name__)

BRIEFING_HOOK_KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "📊 Chart", "callback_data": "chart"},
            {"text": "📈 vs last time", "callback_data": "compare"},
            {"text": "🎯 Next session", "callback_data": "next"},
            {"text": "❓ Ask", "callback_data": "ask"},
        ]
    ]
}


class StravaLike(Protocol):
    def get_activity(self, activity_id: int) -> dict: ...
    def get_activity_streams(
        self, activity_id: int, keys: list[str], resolution: str = "high"
    ) -> dict: ...
    def get_activity_laps(self, activity_id: int) -> list[dict]: ...


class TelegramLike(Protocol):
    def send_markdown(
        self, chat_id: int, markdown: str, reply_markup: dict | None = None
    ) -> list[dict]: ...
    def send_photo(
        self, chat_id: int, photo: BytesIO, caption_html: str | None = None
    ) -> dict: ...
    def send_chat_action(self, chat_id: int, action: str = "typing") -> None: ...


class TokenStoreLike(Protocol):
    def get(self) -> Any: ...
    def clear(self) -> None: ...


@dataclass
class WorkerDeps:
    owner_chat_id: int
    training_goal_default: str
    strava: StravaLike | None
    telegram: TelegramLike
    orchestrator: OrchestratorAgent
    strength_analyst: StrengthAnalystAgent
    endurance_analyst: EnduranceAnalystAgent
    chart_agent: ChartAgent
    conversation: ConversationAgent
    session_manager: SessionManager
    profile_repo: ProfileRepo
    exercise_history: ExerciseHistoryRepo
    event_log: EventLog
    muscle_resolver: Any | None = None
    muscle_repo: Any | None = None
    token_store: TokenStoreLike | None = None
    db: Database | None = None
    llm_analysis_enabled: bool = True
    briefing_min_duration_seconds: int = 0
    briefing_min_distance_meters: int = 0


def handle_post(
    headers: dict[str, str],
    body: bytes,
    *,
    endpoint_url: str,
    current_signing_key: str,
    next_signing_key: str,
    deps: WorkerDeps,
) -> WebResponse:
    signature = headers.get("Upstash-Signature") or headers.get("upstash-signature")
    if not verify_qstash_signature(
        signature,
        body,
        endpoint_url=endpoint_url,
        current_signing_key=current_signing_key,
        next_signing_key=next_signing_key,
    ):
        return WebResponse.json(401, {"error": "invalid signature"})

    payload = json.loads(body)
    kind = payload.get("kind")
    event_hash = payload.get("event_hash")

    try:
        if kind == "strava_activity":
            process_strava_activity(payload, deps)
        elif kind == "strava_deauthorized":
            process_strava_deauthorized(deps)
        elif kind == "telegram_non_owner":
            process_telegram_non_owner(payload, deps)
        elif kind == "telegram_update":
            process_telegram_update(payload["update"], deps)
        else:
            logger.warning("Unknown worker payload kind: %s", kind)
    except Exception:
        logger.exception("Worker failed processing kind=%s", kind)
        if event_hash:
            deps.event_log.mark_failed(event_hash)
        return WebResponse.json(200, {"status": "error_logged"})

    if event_hash:
        deps.event_log.mark_done(event_hash)
    return WebResponse.json(200, {"status": "done"})


# ── Strava Activity Pipeline ──────────────────────────────────────────────────


def _meets_briefing_threshold(activity: dict, deps: WorkerDeps) -> bool:
    sport_type = activity.get("sport_type") or activity.get("type")
    if sport_type == "WeightTraining":
        duration_s = int(activity.get("elapsed_time", 0) or 0)
        return duration_s >= deps.briefing_min_duration_seconds

    duration_s = int(activity.get("moving_time", activity.get("elapsed_time", 0)) or 0)
    distance_m = float(activity.get("distance", 0) or 0)
    if deps.briefing_min_duration_seconds and duration_s < deps.briefing_min_duration_seconds:
        return False
    return not (deps.briefing_min_distance_meters and distance_m < deps.briefing_min_distance_meters)


def process_strava_activity(payload: dict, deps: WorkerDeps) -> None:
    if payload.get("aspect_type") == "delete":
        return
    if deps.strava is None:
        logger.warning("Received Strava activity payload but Strava integration is disabled.")
        return

    activity = deps.strava.get_activity(int(payload["object_id"]))
    if not _meets_briefing_threshold(activity, deps):
        logger.info("Skipping briefing for activity %s (below configured threshold).", activity.get("id"))
        return

    sport_type = activity.get("sport_type") or activity.get("type")
    if sport_type == "WeightTraining":
        _run_strength_briefing(activity, deps)
    else:
        _run_endurance_briefing(activity, deps)


def _deterministic_strength_analysis(context: StrengthWorkoutContext) -> StrengthAnalysis:
    went_well = [
        f"Logged {context.total_volume_kg:,.0f} kg across {context.working_set_count} working sets.",
    ]
    if context.personal_records:
        went_well.append(f"Hit {len(context.personal_records)} new PR(s) in this session.")
    overloaded = [e.exercise_name for e in context.exercises if e.comparison and e.comparison.progressive_overload]
    if overloaded:
        went_well.append(f"Progressive overload on: {', '.join(overloaded[:3])}.")

    to_improve = []
    if context.push_pull_ratio is not None and (context.push_pull_ratio > 1.5 or context.push_pull_ratio < 0.67):
        to_improve.append(f"Push/pull ratio was {context.push_pull_ratio:.2f}; balance antagonistic work next week.")
    if not to_improve:
        to_improve.append("Keep progressive overload steady by adding 1 rep or 1.25–2.5 kg on top sets.")

    watch_out = "; ".join(context.parser_warnings[:2]) if context.parser_warnings else None
    return StrengthAnalysis(
        headline=f"{context.title} — {context.total_volume_kg:,.0f} kg total volume",
        what_went_well=went_well,
        what_to_improve=to_improve,
        next_session="Prioritize compound lifts at matched or slightly higher load after full recovery.",
        watch_out=watch_out,
    )


def _deterministic_endurance_analysis(context: EnduranceWorkoutContext) -> EnduranceAnalysis:
    km = context.distance_m / 1000.0
    mins = context.moving_time_s / 60.0
    went_well = [f"Completed {km:.2f} km in {mins:.0f} min ({context.classification.value.replace('_', ' ')})."]
    if context.decoupling_pct is not None:
        went_well.append(f"Aerobic decoupling: {context.decoupling_pct:.1f}%.")

    to_improve = ["Keep easy days conversational (Z1–Z2) to build aerobic efficiency."]
    load_line = "Load history is still warming up."
    if context.load_context and context.load_context.acwr > 0:
        load_line = (
            f"7d load: {context.load_context.weekly_distance_km:.1f} km | "
            f"ACWR: {context.load_context.acwr:.2f}."
        )

    return EnduranceAnalysis(
        classification=context.classification,
        classification_confidence=context.classification_confidence,
        headline=f"{context.sport_type} — {km:.2f} km ({context.classification.value.replace('_', ' ')})",
        execution=f"Moving time {mins:.0f} min.",
        what_went_well=went_well,
        what_to_improve=to_improve,
        next_session="Adjust your next run intensity based on fatigue and recent acute load.",
        load_context=load_line,
    )


def _safe_recent_history(deps: ExerciseHistoryRepo, sport_filter: str) -> str:
    fn = getattr(deps, "get_recent_activity_summaries", None)
    if not callable(fn):
        return "[]"
    try:
        return json.dumps(fn(sport_filter=sport_filter, limit=5))
    except Exception:
        logger.warning("Could not load recent %s history.", sport_filter)
        return "[]"


def _safe_endurance_load_window(
    repo: ExerciseHistoryRepo,
    as_of: datetime,
) -> tuple[float, float, float | None]:
    fn = getattr(repo, "get_endurance_load_window", None)
    if not callable(fn):
        return 0.0, 0.0, None
    try:
        return fn(as_of)
    except Exception:
        logger.warning("Could not compute endurance load window.")
        return 0.0, 0.0, None


def _run_strength_briefing(activity: dict, deps: WorkerDeps) -> None:
    start_time = datetime.fromisoformat(activity["start_date"].replace("Z", "+00:00"))
    parsed = parse_hevy_strava_description(
        activity.get("description") or "", activity.get("name", "Workout")
    )

    previous_occurrences = {}
    exercise_bests = {}
    for ex in parsed.exercises:
        key = normalize_exercise_name(ex.exercise_name)
        prev = deps.exercise_history.get_previous_occurrence(key, before=start_time)
        if prev:
            previous_occurrences[key] = prev
        exercise_bests[key] = deps.exercise_history.get_exercise_bests(key)
    session_bests = deps.exercise_history.get_session_bests()

    context = build_strength_context(
        activity,
        previous_occurrences=previous_occurrences,
        exercise_bests=exercise_bests,
        session_bests=session_bests,
        resolver=deps.muscle_resolver,
    )
    deps.exercise_history.record_strength_session(activity_raw_json=activity, context=context)

    profile = deps.profile_repo.get()
    recent_history_json = _safe_recent_history(deps.exercise_history, "strength")
    if deps.llm_analysis_enabled:
        try:
            analysis = deps.strength_analyst.analyze(
                context=context,
                recent_history_json=recent_history_json,
                raw_activity_text=activity.get("description") or "",
                training_goal=profile.training_goal,
            )
        except Exception:
            logger.exception("Strength analyst LLM failed; using deterministic fallback.")
            analysis = _deterministic_strength_analysis(context)
    else:
        analysis = _deterministic_strength_analysis(context)

    chart_bytes = (
        strength_charts.s01_volume_by_muscle(context.volume_by_muscle_group)
        if context.volume_by_muscle_group
        else None
    )
    analysis_text = _format_analysis_sections(
        analysis.what_went_well,
        analysis.what_to_improve,
        analysis.next_session,
        analysis.watch_out,
    )
    _send_briefing_burst(
        deps,
        activity_id=context.strava_activity_id,
        headline=f"⚡ {analysis.headline}",
        breakdown=_format_strength_breakdown(context),
        chart=chart_bytes,
        chart_caption="Volume by muscle group",
        analysis=analysis_text,
        focus=FocusRef(
            type=FocusType.WORKOUT,
            ref=str(context.strava_activity_id),
            label=context.title,
            set_at=start_time.timestamp(),
            set_by="briefing",
        ),
    )


def _run_endurance_briefing(
    activity: dict,
    deps: WorkerDeps,
    *,
    streams: dict | None = None,
    laps: list[dict] | None = None,
) -> None:
    start_time = datetime.fromisoformat(activity["start_date"].replace("Z", "+00:00"))
    if streams is None:
        if deps.strava is None:
            streams = {}
        else:
            streams = deps.strava.get_activity_streams(
                int(activity["id"]),
                ["time", "heartrate", "distance", "altitude", "velocity_smooth", "cadence", "grade_smooth", "moving"],
            )
    if laps is None:
        laps = deps.strava.get_activity_laps(int(activity["id"])) if deps.strava is not None else []
    profile = deps.profile_repo.get()
    acute_7d, chronic_28d, median_28d = _safe_endurance_load_window(deps.exercise_history, start_time)

    context = build_endurance_context(
        activity,
        streams,
        laps,
        profile=profile,
        median_28d_distance_m=median_28d,
        acute_7d_load=acute_7d,
        chronic_28d_load=chronic_28d,
    )
    deps.exercise_history.record_endurance_session(activity_raw_json=activity, context=context)

    recent_history_json = _safe_recent_history(deps.exercise_history, "endurance")
    if deps.llm_analysis_enabled:
        try:
            analysis = deps.endurance_analyst.analyze(
                context=context,
                recent_history_json=recent_history_json,
                raw_activity_text=activity.get("description") or "",
                training_goal=profile.training_goal,
            )
        except Exception:
            logger.exception("Endurance analyst LLM failed; using deterministic fallback.")
            analysis = _deterministic_endurance_analysis(context)
    else:
        analysis = _deterministic_endurance_analysis(context)

    chart_bytes = (
        endurance_charts.e01_hr_zone_distribution(context.zone_distribution)
        if context.zone_distribution
        else None
    )
    analysis_text = (
        _format_analysis_sections(
            analysis.what_went_well,
            analysis.what_to_improve,
            analysis.next_session,
            None,
        )
        + f"\n\n{analysis.load_context}"
    )

    _send_briefing_burst(
        deps,
        activity_id=context.strava_activity_id,
        headline=f"⚡ {analysis.headline}",
        breakdown=_format_endurance_breakdown(context),
        chart=chart_bytes,
        chart_caption="Time in HR zone",
        analysis=analysis_text,
        focus=FocusRef(
            type=FocusType.ACTIVITY,
            ref=str(context.strava_activity_id),
            label=f"{context.sport_type} — {start_time:%d %b}",
            set_at=start_time.timestamp(),
            set_by="briefing",
        ),
    )


def _send_briefing_burst(
    deps: WorkerDeps,
    *,
    activity_id: int,
    headline: str,
    breakdown: str,
    chart: BytesIO | None,
    chart_caption: str,
    analysis: str,
    focus: FocusRef,
) -> None:
    chat_id = deps.owner_chat_id
    deps.telegram.send_chat_action(chat_id)
    sent_ids: list[int] = []
    for text in (headline, breakdown):
        responses = deps.telegram.send_markdown(chat_id, text)
        sent_ids.extend(_extract_message_ids(responses))
    if chart is not None:
        photo_resp = deps.telegram.send_photo(chat_id, chart, caption_html=chart_caption)
        mid = photo_resp.get("result", {}).get("message_id")
        if isinstance(mid, int):
            sent_ids.append(mid)
    analysis_responses = deps.telegram.send_markdown(chat_id, analysis)
    sent_ids.extend(_extract_message_ids(analysis_responses))
    deps.telegram.send_markdown(
        chat_id,
        "💬 Ask me anything about this session",
        reply_markup=BRIEFING_HOOK_KEYBOARD,
    )

    record_briefing = getattr(deps.exercise_history, "record_briefing", None)
    if callable(record_briefing):
        try:
            record_briefing(activity_id, sent_ids, f"{headline}\n\n{breakdown}\n\n{analysis}")
        except Exception:
            logger.warning("Failed recording briefing archive for activity %s.", activity_id)

    state, _ = deps.session_manager.get_or_create(chat_id, fallback_focus=focus)
    state.set_focus(focus)
    state.mode = "conversation"
    deps.session_manager.save(state)


def _extract_message_ids(responses: list[dict] | None) -> list[int]:
    if not responses:
        return []
    ids: list[int] = []
    for item in responses:
        if isinstance(item, dict):
            mid = item.get("result", {}).get("message_id")
            if isinstance(mid, int):
                ids.append(mid)
    return ids


def _format_analysis_sections(
    went_well: list[str],
    to_improve: list[str],
    next_session: str,
    watch_out: str | None,
) -> str:
    lines = ["**What went well**"]
    lines.extend(f"- {bullet}" for bullet in went_well)
    lines.append("\n**What to improve**")
    lines.extend(f"- {bullet}" for bullet in to_improve)
    lines.append(f"\n**Next session**\n{next_session}")
    if watch_out:
        lines.append(f"\n**Watch out**\n{watch_out}")
    return "\n".join(lines)


def _format_strength_breakdown(context: StrengthWorkoutContext) -> str:
    lines = [
        f"**{context.title}**",
        f"Total volume: {context.total_volume_kg:,.0f} kg over {context.working_set_count} working sets",
    ]
    for ex in context.exercises:
        lines.append(f"- {ex.exercise_name}: {ex.working_set_count} sets, top set {ex.top_set_weight_kg:g} kg")
    return "\n".join(lines)


def _format_endurance_breakdown(context: EnduranceWorkoutContext) -> str:
    return (
        f"**{context.sport_type}** — {context.distance_m / 1000.0:.2f} km in {context.moving_time_s / 60.0:.0f} min\n"
        f"Classification: {context.classification.value} (confidence {context.classification_confidence:.0%})"
    )


# ── Strava Deauthorization ───────────────────────────────────────────────────


def process_strava_deauthorized(deps: WorkerDeps) -> None:
    if deps.token_store is not None:
        try:
            deps.token_store.clear()
        except Exception:
            logger.exception("Failed clearing revoked Strava tokens.")
    deps.telegram.send_markdown(
        deps.owner_chat_id,
        "⚠️ Strava revoked VayuFit's access. Stored tokens were cleared — run `scripts/bootstrap_oauth.py` to reconnect.",
    )


# ── Telegram Dispatch ────────────────────────────────────────────────────────


def process_telegram_non_owner(payload: dict, deps: WorkerDeps) -> None:
    deps.telegram.send_markdown(int(payload["chat_id"]), "This VayuFit bot is private.")


def process_telegram_update(update: dict, deps: WorkerDeps) -> None:
    message = update.get("message") or (update.get("callback_query") or {}).get("message")
    if message is None:
        return
    chat_id = int(message["chat"]["id"])
    text = (update.get("message") or {}).get("text", "") or ""
    callback_data = (update.get("callback_query") or {}).get("data")

    if text.startswith("/"):
        _handle_command(text, chat_id, deps)
        return
    if callback_data:
        _handle_callback(str(callback_data), chat_id, deps)
        return
    if text.strip():
        _handle_conversation_turn(text.strip(), chat_id, deps)


def _handle_command(text: str, chat_id: int, deps: WorkerDeps) -> None:
    parts = text.strip().split(maxsplit=1)
    command = parts[0].split("@")[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""

    if command == "/start":
        deps.telegram.send_markdown(
            chat_id,
            "👋 I'm **VayuFit**. Send `/log` to record a lift or run (or `/demo` to try a sample briefing), "
            "and I'll reply with deep-dive analytics, a chart, and 30 minutes of coaching Q&A. Try `/help` for commands.",
        )
    elif command == "/help":
        deps.telegram.send_markdown(
            chat_id,
            "**VayuFit Commands**\n"
            "- `/log` — log a lifting workout or run directly in Telegram\n"
            "- `/demo [run]` — send a sample workout briefing end-to-end\n"
            "- `/last` — resend the most recent briefing\n"
            "- `/week` — 7-day lifting & endurance summary\n"
            "- `/pr` — recent personal records\n"
            "- `/chart [exercise]` — render a progress chart\n"
            "- `/compare` — compare the current focus vs last session\n"
            "- `/profile [field value]` — view or update goal, HR zones, bodyweight, units\n"
            "- `/muscles [override ...]` — view or fix learned exercise muscle mappings\n"
            "- `/forget` — clear current conversation memory\n"
            "- `/debug` — show recent webhook event status",
        )
    elif command == "/log":
        _handle_log_command(args, chat_id, deps)
    elif command == "/demo":
        _handle_demo_command(args, chat_id, deps)
    elif command == "/last":
        _handle_last_command(chat_id, deps)
    elif command == "/forget":
        deps.session_manager.forget(chat_id)
        deps.telegram.send_markdown(chat_id, "Cleared. Fresh start.")
    elif command == "/profile":
        _handle_profile_command(args, chat_id, deps)
    elif command == "/week":
        _handle_week_command(chat_id, deps)
    elif command == "/pr":
        _handle_pr_command(chat_id, deps)
    elif command == "/chart":
        _handle_chart_command(args, chat_id, deps)
    elif command == "/compare":
        _handle_conversation_turn("Compare this session to last time.", chat_id, deps)
    elif command == "/muscles":
        _handle_muscles_command(args, chat_id, deps)
    elif command == "/debug":
        _handle_debug_command(chat_id, deps)
    else:
        deps.telegram.send_markdown(chat_id, "Unknown command. Try `/help`.")


def _handle_last_command(chat_id: int, deps: WorkerDeps) -> None:
    get_cached = getattr(deps.exercise_history, "get_latest_briefing_text", None)
    if callable(get_cached):
        cached = get_cached()
        if cached is not None:
            _, cached_text = cached
            deps.telegram.send_markdown(chat_id, cached_text, reply_markup=BRIEFING_HOOK_KEYBOARD)
            return

    activity_id = deps.exercise_history.get_most_recent_activity_id()
    if activity_id is None:
        deps.telegram.send_markdown(
            chat_id,
            "Nothing logged yet — once a run or lifting session syncs from Strava, `/last` will show it.",
        )
        return

    if deps.strava is None:
        deps.telegram.send_markdown(
            chat_id,
            "No cached briefing found for the last activity (Strava sync is disabled). Try `/log` or `/demo`.",
        )
        return

    activity = deps.strava.get_activity(activity_id)
    sport_type = activity.get("sport_type") or activity.get("type")
    if sport_type == "WeightTraining":
        _run_strength_briefing(activity, deps)
    else:
        _run_endurance_briefing(activity, deps)


def _handle_week_command(chat_id: int, deps: WorkerDeps) -> None:
    if deps.db is None:
        deps.telegram.send_markdown(chat_id, "Weekly stats database is unavailable right now.")
        return
    stats = compute_weekly_stats(deps.db)
    deps.telegram.send_markdown(chat_id, weekly_digest_text(**stats))


def _handle_pr_command(chat_id: int, deps: WorkerDeps) -> None:
    get_prs = getattr(deps.exercise_history, "get_recent_prs", None)
    if not callable(get_prs):
        deps.telegram.send_markdown(chat_id, "Ask me e.g. \"what's my bench PR?\" to query exercise bests.")
        return
    prs = get_prs(limit=10)
    if not prs:
        deps.telegram.send_markdown(chat_id, "No personal records recorded yet — keep logging!")
        return
    lines = ["**Recent Personal Records**"]
    for key, rtype, value, achieved_at in prs:
        label = "Session Total" if key == "__session__" else key.replace("_", " ").title()
        lines.append(f"- **{label}** ({rtype.replace('_', ' ')}): `{value:g}` ({achieved_at:%Y-%m-%d})")
    deps.telegram.send_markdown(chat_id, "\n".join(lines))


def _handle_chart_command(args: str, chat_id: int, deps: WorkerDeps) -> None:
    if args:
        _render_and_send_exercise_chart(args, chat_id, deps)
        return
    _handle_conversation_turn("Show me a chart for my current focus or recent progress.", chat_id, deps)


def _handle_muscles_command(args: str, chat_id: int, deps: WorkerDeps) -> None:
    if deps.muscle_repo is None:
        deps.telegram.send_markdown(chat_id, "Muscle mapping store is not wired.")
        return

    if not args:
        rows = deps.muscle_repo.all()
        if not rows:
            deps.telegram.send_markdown(
                chat_id,
                "No learned muscle mappings yet. Unknown exercises are classified automatically as you log them.",
            )
            return
        lines = ["**Learned Muscle Mappings**"]
        for _key, display, primary, secondary, source in rows[:25]:
            sec = f" | sec: {', '.join(secondary)}" if secondary else ""
            lines.append(f"- **{display}** (`{source}`): {', '.join(primary)}{sec}")
        lines.append("\nOverride with: `/muscles <exercise> | <primary1,primary2> | <secondary>`")
        deps.telegram.send_markdown(chat_id, "\n".join(lines))
        return

    segments = [seg.strip() for seg in args.split("|")]
    if len(segments) < 2:
        deps.telegram.send_markdown(
            chat_id,
            "Usage: `/muscles <exercise> | <primary1,primary2> | [secondary1,secondary2]`",
        )
        return
    name = segments[0]
    primary = [g.strip().lower() for g in segments[1].split(",") if g.strip().lower() in ALLOWED_GROUPS]
    secondary = (
        [
            g.strip().lower()
            for g in segments[2].split(",")
            if g.strip().lower() in ALLOWED_GROUPS and g.strip().lower() not in primary
        ]
        if len(segments) >= 3
        else []
    )
    if not primary:
        deps.telegram.send_markdown(
            chat_id,
            f"No valid primary muscle groups found. Allowed: {', '.join(sorted(ALLOWED_GROUPS))}",
        )
        return
    key = normalize_exercise_name(name)
    deps.muscle_repo.save(key, name, primary, secondary, source="manual")
    deps.telegram.send_markdown(
        chat_id,
        f"Saved manual override for **{name}**: primary={', '.join(primary)}, secondary={', '.join(secondary) or 'none'}.",
    )


def _handle_debug_command(chat_id: int, deps: WorkerDeps) -> None:
    recent_fn = getattr(deps.event_log, "recent", None)
    if not callable(recent_fn):
        deps.telegram.send_markdown(chat_id, "Event log summary unavailable.")
        return
    rows = recent_fn(limit=8)
    if not rows:
        deps.telegram.send_markdown(chat_id, "No webhook events recorded yet.")
        return
    lines = ["**Recent Webhook Events**"]
    for provider, status, h_prefix, ts in rows:
        lines.append(f"- `{provider}` `{status}` (`{h_prefix}`) at {ts}")
    deps.telegram.send_markdown(chat_id, "\n".join(lines))


def _handle_profile_command(args: str, chat_id: int, deps: WorkerDeps) -> None:
    if not args:
        profile = deps.profile_repo.get()
        deps.telegram.send_markdown(
            chat_id,
            f"**VayuFit Profile**\n"
            f"- Goal: {profile.training_goal}\n"
            f"- MAX_HR: {profile.max_hr}\n"
            f"- RESTING_HR: {profile.resting_hr}\n"
            f"- LTHR: {profile.lthr}\n"
            f"- Bodyweight: {profile.bodyweight_kg} {profile.weight_unit}\n"
            f"- Units: {profile.weight_unit}/{profile.distance_unit}",
        )
        return

    lowered = args.lower()
    if lowered.startswith("goal "):
        new_goal = args[5:].strip()
        if not new_goal:
            deps.telegram.send_markdown(chat_id, "Goal text cannot be empty.")
            return
        deps.profile_repo.update(training_goal=new_goal)
        deps.telegram.send_markdown(
            chat_id,
            f"Updated training goal to: **{new_goal}**.",
        )
        return

    tokens = args.split(maxsplit=1)
    if len(tokens) == 2:
        field, raw_val = tokens[0].lower(), tokens[1].strip()
        try:
            if field in {"max_hr", "resting_hr", "lthr"}:
                deps.profile_repo.update(**{field: int(raw_val)})
                deps.telegram.send_markdown(chat_id, f"Updated `{field}` to `{int(raw_val)}`.")
                return
            if field == "bodyweight_kg":
                deps.profile_repo.update(bodyweight_kg=float(raw_val))
                deps.telegram.send_markdown(chat_id, f"Updated `bodyweight_kg` to `{float(raw_val):.1f}`.")
                return
            if field == "weight_unit" and raw_val.lower() in {"kg", "lbs"}:
                deps.profile_repo.update(weight_unit=raw_val.lower())
                deps.telegram.send_markdown(chat_id, f"Updated `weight_unit` to `{raw_val.lower()}`.")
                return
            if field == "distance_unit" and raw_val.lower() in {"km", "mi"}:
                deps.profile_repo.update(distance_unit=raw_val.lower())
                deps.telegram.send_markdown(chat_id, f"Updated `distance_unit` to `{raw_val.lower()}`.")
                return
        except ValueError:
            deps.telegram.send_markdown(chat_id, f"Invalid value for `{field}`: `{raw_val}`.")
            return

    deps.telegram.send_markdown(
        chat_id,
        "Usage: `/profile`, `/profile goal <text>`, or `/profile <max_hr|resting_hr|lthr|bodyweight_kg|weight_unit|distance_unit> <value>`.",
    )


_MANUAL_RUN_RE = re.compile(
    r"^(?P<sport>run|ride|walk)\s+(?P<dist>\d+(?:\.\d+)?)\s*(?P<dunit>km|mi)\s+"
    r"(?:(?P<hours>\d+)\s*h\s*)?(?P<mins>\d+)\s*m"
    r"(?:\s+hr\s+(?P<hr>\d+))?"
    r"(?:\s+cad\s+(?P<cad>\d+(?:\.\d+)?))?$",
    re.IGNORECASE,
)


def _synthetic_streams(distance_m: float, duration_s: int, avg_hr: int | None) -> dict:
    steps = max(2, min(60, duration_s // 60 + 1))
    dt = duration_s / (steps - 1)
    times = [round(i * dt, 1) for i in range(steps)]
    dists = [round(i * distance_m / (steps - 1), 1) for i in range(steps)]
    vel = distance_m / duration_s if duration_s > 0 else 0.0
    streams: dict[str, dict[str, list]] = {
        "time": {"data": times},
        "distance": {"data": dists},
        "velocity_smooth": {"data": [round(vel, 3)] * steps},
        "moving": {"data": [True] * steps},
    }
    if avg_hr is not None:
        # Gentle realistic cardiac drift across the synthetic stream.
        hrs = [round(avg_hr - 6 + (12 * i / (steps - 1)), 1) for i in range(steps)]
        streams["heartrate"] = {"data": hrs}
    return streams


def _handle_log_command(args: str, chat_id: int, deps: WorkerDeps) -> None:
    if not args:
        deps.telegram.send_markdown(
            chat_id,
            "**Log a Workout**\n"
            "*Lifting (paste Hevy-style lines):*\n"
            "`/log Push Day`\n"
            "`Bench Press (Barbell)`\n"
            "`Set 1: 80 kg x 8`\n"
            "`Set 2: 80 kg x 7`\n\n"
            "*Run / Ride / Walk:*\n"
            "`/log run 10km 54m hr 148`\n"
            "`/log ride 25km 1h10m hr 140`",
        )
        return

    now = datetime.now(UTC)
    synthetic_id = int(now.timestamp() * 1000)

    run_match = _MANUAL_RUN_RE.match(args.strip())
    if run_match:
        sport_raw = run_match.group("sport").capitalize()
        dist_val = float(run_match.group("dist"))
        distance_m = dist_val * (1609.344 if run_match.group("dunit").lower() == "mi" else 1000.0)
        hours = int(run_match.group("hours") or 0)
        mins = int(run_match.group("mins"))
        duration_s = max(60, hours * 3600 + mins * 60)
        avg_hr = int(run_match.group("hr")) if run_match.group("hr") else None
        cad_spm = float(run_match.group("cad")) if run_match.group("cad") else None

        activity = {
            "id": synthetic_id,
            "name": f"{sport_raw} — {dist_val:g}{run_match.group('dunit').lower()}",
            "sport_type": sport_raw,
            "start_date": now.isoformat().replace("+00:00", "Z"),
            "distance": distance_m,
            "moving_time": duration_s,
            "elapsed_time": duration_s,
            "average_heartrate": avg_hr,
            "max_heartrate": avg_hr + 15 if avg_hr else None,
            "average_cadence": cad_spm / 2.0 if cad_spm else None,
            "description": f"Logged manually via Telegram: {args}",
        }
        _run_endurance_briefing(
            activity,
            deps,
            streams=_synthetic_streams(distance_m, duration_s, avg_hr),
            laps=[],
        )
        return

    lines = args.splitlines()
    title = lines[0].strip() if len(lines) > 1 and not re.search(r"\d+\s*(kg|lbs?)", lines[0], re.IGNORECASE) else "Logged Workout"
    description = "\n".join(lines[1:]) if title != "Logged Workout" else args
    parsed = parse_hevy_strava_description(description, title)
    if not parsed.exercises:
        deps.telegram.send_markdown(
            chat_id,
            "I couldn't parse any exercises or run summary from that. Send `/log` alone for examples.",
        )
        return

    activity = {
        "id": synthetic_id,
        "name": title,
        "sport_type": "WeightTraining",
        "start_date": now.isoformat().replace("+00:00", "Z"),
        "elapsed_time": max(600, sum(len(ex.sets) for ex in parsed.exercises) * 180),
        "description": description,
    }
    _run_strength_briefing(activity, deps)


def _handle_demo_command(args: str, chat_id: int, deps: WorkerDeps) -> None:
    if args.strip().lower() == "run":
        _handle_log_command("run 10km 54m hr 148 cad 176", chat_id, deps)
        return
    demo_workout = (
        "Upper Body Demo\n"
        "Shoulder Press (Dumbbell)\n"
        "Set 1: 40 kg x 8\n"
        "Set 2: 50 kg x 8\n"
        "Lat Pulldown (Cable)\n"
        "Set 1: 60 kg x 10\n"
        "Set 2: 65 kg x 8"
    )
    _handle_log_command(demo_workout, chat_id, deps)


def _handle_callback(callback_data: str, chat_id: int, deps: WorkerDeps) -> None:
    deps.session_manager.get_or_create(chat_id)
    if callback_data == "ask":
        deps.telegram.send_markdown(chat_id, "Go ahead — ask away.")
        return
    if callback_data == "chart":
        _handle_conversation_turn("Show me a chart for my current session or progress.", chat_id, deps)
        return
    _handle_conversation_turn(f"[{callback_data}]", chat_id, deps)


def _render_and_send_exercise_chart(exercise_name: str, chat_id: int, deps: WorkerDeps) -> bool:
    series_fn = getattr(deps.exercise_history, "get_exercise_e1rm_series", None)
    if not callable(series_fn):
        deps.telegram.send_markdown(chat_id, "Chart history store is unavailable right now.")
        return False

    key = normalize_exercise_name(exercise_name)
    points = series_fn(key, limit=20)
    if not points:
        deps.telegram.send_markdown(
            chat_id,
            f"No logged working sets found for **{exercise_name}** yet.",
        )
        return False

    png = strength_charts.s03_e1rm_trend(exercise_name.title(), points)
    deps.telegram.send_photo(chat_id, png, caption_html=f"e1RM progression — {exercise_name.title()}")
    return True


def _maybe_send_conversation_chart(
    route: OrchestratorOutput,
    session_context: str,
    chat_id: int,
    deps: WorkerDeps,
) -> LastChart | None:
    if not route.needs_chart and route.route_to != "chart":
        return None

    available_keys: list[str] = ["s02_volume_trend", "s08_pr_timeline"]
    if route.target_entity and route.target_entity.type == "exercise":
        available_keys.insert(0, "s03_e1rm_trend")

    selection = deps.chart_agent.select(
        session_context=session_context,
        available_data_keys_json=json.dumps(available_keys),
        trigger_reason=f"intent={route.intent.value}",
        default_chart_id=available_keys[0],
    )
    params = {p.key: p.value for p in selection.params}

    if selection.chart_id == "s03_e1rm_trend" or (
        route.target_entity and route.target_entity.type == "exercise"
    ):
        exercise = params.get("exercise") or (route.target_entity.ref if route.target_entity else "")
        if exercise and _render_and_send_exercise_chart(exercise, chat_id, deps):
            return LastChart(chart_id="s03_e1rm_trend", params={"exercise": exercise})

    summaries_fn = getattr(deps.exercise_history, "get_recent_activity_summaries", None)
    if selection.chart_id == "s02_volume_trend" and callable(summaries_fn):
        rows = summaries_fn(sport_filter="strength", limit=15)
        pts = [
            (datetime.fromisoformat(r["date"]), float(r["total_volume_kg"]))
            for r in reversed(rows)
            if r.get("total_volume_kg", 0) > 0
        ]
        if pts:
            png = strength_charts.s02_volume_trend(pts)
            deps.telegram.send_photo(chat_id, png, caption_html="Recent session volume trend")
            return LastChart(chart_id="s02_volume_trend", params={})

    return None


def _fetch_data_for_turn(route: OrchestratorOutput, deps: WorkerDeps) -> dict:
    if "none" in route.needs_data or route.target_entity is None:
        return {}

    target = route.target_entity
    if target.type == "exercise":
        key = normalize_exercise_name(target.ref)
        bests = deps.exercise_history.get_exercise_bests(key)
        previous = deps.exercise_history.get_previous_occurrence(key, before=datetime.now(UTC))
        found = bool(
            previous
            or bests.heaviest_weight_kg
            or bests.best_e1rm_kg
            or bests.highest_exercise_volume_kg
        )
        return {
            "exercise": target.ref,
            "found_in_history": found,
            "bests": bests.model_dump(),
            "most_recent_occurrence": previous.model_dump(mode="json") if previous else None,
        }

    if target.type == "period":
        if deps.db is None:
            return {}
        stats = compute_weekly_stats(deps.db)
        return {"period": target.ref or "last_7_days", **stats}

    return {}


def _handle_conversation_turn(text: str, chat_id: int, deps: WorkerDeps) -> None:
    profile = deps.profile_repo.get()
    state, is_new = deps.session_manager.get_or_create(chat_id)

    prefix = ""
    if is_new and state.focus and contains_pronoun(text):
        prefix = soft_confirmation_prefix(state.focus)

    session_context = state.prompt_context_block()
    route = deps.orchestrator.route(session_context=session_context, user_message=text)

    now_ts = datetime.now(UTC).timestamp()
    for resolved in route.resolved_pronouns:
        state.push_entity(
            EntityRef(type="resolved", ref=resolved.resolved_to, label=resolved.resolved_to, ts=now_ts)
        )

    fetched_data = _fetch_data_for_turn(route, deps)
    last_chart = _maybe_send_conversation_chart(route, session_context, chat_id, deps)
    if last_chart is not None:
        state.last_chart = last_chart

    try:
        reply = deps.conversation.reply(
            training_goal=profile.training_goal,
            session_context=session_context,
            recent_turns="\n".join(f"{t.role}: {t.text}" for t in state.turns[-6:]),
            fetched_data_json=json.dumps(fetched_data),
            raw_activity_text="",
            user_message=text,
        )
        reply_text = reply.reply_markdown
        updated_focus = reply.updated_focus
    except Exception:
        logger.exception("Conversation agent failed; sending fallback message.")
        reply_text = (
            "I couldn't reach my coaching model right now. Try `/week`, `/pr`, or `/last` for instant deterministic stats."
        )
        updated_focus = None

    state.push_turn(Turn(role="user", text=text, ts=now_ts, intent=route.intent))
    state.push_turn(Turn(role="assistant", text=reply_text, ts=now_ts))
    if updated_focus and updated_focus.type in {t.value for t in FocusType}:
        state.set_focus(
            FocusRef(
                type=FocusType(updated_focus.type),
                ref=updated_focus.ref,
                label=updated_focus.ref,
                set_at=now_ts,
                set_by="user_mention",
            )
        )
    deps.session_manager.save(state)

    deps.telegram.send_markdown(chat_id, f"{prefix}{reply_text}" if prefix else reply_text)
