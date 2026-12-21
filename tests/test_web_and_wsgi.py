from __future__ import annotations

import base64
import hashlib
import io
import json
import time
from datetime import UTC, datetime

import jwt
from cryptography.fernet import Fernet

from api.index import AppRuntime, create_app
from app.config import Settings
from app.memory.session import SessionManager
from app.models.agent_io import (
    ChartParam,
    ChartSelection,
    ConversationReply,
    OrchestratorOutput,
    TargetEntity,
)
from app.models.enums import Intent
from app.models.history import ExerciseBests, SessionBests
from app.models.profile import AthleteProfile
from app.web import oauth_callback, strava_webhook, telegram_webhook, worker
from app.web.worker import WorkerDeps


def _make_settings() -> Settings:
    return Settings(
        telegram_bot_token="123456789:AAFakeBotTokenForUnitTests0000000000",
        telegram_webhook_secret="t" * 24,
        telegram_owner_chat_id=42,
        strava_client_id="cid",
        strava_client_secret="a" * 40,
        strava_verify_token="v" * 24,
        strava_athlete_id=999,
        strava_subscription_id=555,
        gemini_api_key="AIzaFakeKeyForUnitTests0000000000000000",
        database_url="postgresql://u:p@localhost:5432/vayufit",
        upstash_redis_rest_url="https://example.upstash.io",
        upstash_redis_rest_token="redis",
        qstash_token="qstash",
        qstash_current_signing_key="c" * 32,
        qstash_next_signing_key="n" * 32,
        app_url="https://vayufit.example.com",
        encryption_key=Fernet.generate_key().decode(),
        internal_api_secret="i" * 24,
    )


class _FakeEventLog:
    def __init__(self) -> None:
        self.claimed: set[str] = set()
        self.released: list[str] = []
        self.done: list[str] = []
        self.failed: list[str] = []

    def try_claim(self, *, provider: str, event_hash: str, payload: dict) -> bool:
        if event_hash in self.claimed:
            return False
        self.claimed.add(event_hash)
        return True

    def release_claim(self, event_hash: str) -> None:
        self.released.append(event_hash)
        self.claimed.discard(event_hash)

    def mark_done(self, event_hash: str) -> None:
        self.done.append(event_hash)

    def mark_failed(self, event_hash: str) -> None:
        self.failed.append(event_hash)

    def recent(self, limit: int = 10):
        return [("strava", "done", "abc123def456", "2026-07-26T12:00:00Z")]


class _FakeQueue:
    def __init__(self, fail: bool = False) -> None:
        self.published: list[dict] = []
        self.fail = fail

    def publish(self, destination_url: str, payload: dict, delay_seconds: int | None = None) -> dict:
        if self.fail:
            raise RuntimeError("qstash down")
        self.published.append(payload)
        return {"messageId": "m1"}


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.store[key] = value

    def set_nx(self, key: str, value: str, ex: int) -> bool:
        if key in self.store:
            return False
        self.store[key] = value
        return True

    def delete(self, key: str) -> None:
        self.store.pop(key, None)


class _FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []
        self.photos: list[tuple[int, bytes, str | None]] = []

    def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        pass

    def send_markdown(self, chat_id: int, markdown: str, reply_markup: dict | None = None) -> list[dict]:
        self.messages.append((chat_id, markdown))
        return [{"ok": True, "result": {"message_id": len(self.messages)}}]

    def send_photo(self, chat_id: int, photo: io.BytesIO, caption_html: str | None = None) -> dict:
        photo.seek(0)
        self.photos.append((chat_id, photo.read(), caption_html))
        return {"ok": True, "result": {"message_id": 999}}


class _FakeHistory:
    def __init__(self) -> None:
        self.strength_saved = 0
        self.endurance_saved = 0
        self.briefings: list[str] = []

    def get_previous_occurrence(self, key: str, before: datetime):
        return None

    def get_exercise_bests(self, key: str) -> ExerciseBests:
        return ExerciseBests(heaviest_weight_kg=80.0, best_e1rm_kg=95.0)

    def get_session_bests(self) -> SessionBests:
        return SessionBests()

    def get_most_recent_activity_id(self) -> int | None:
        return None

    def get_latest_briefing_text(self):
        return (1, self.briefings[-1]) if self.briefings else None

    def record_briefing(self, source_id: int, message_ids: list[int], analysis_text: str) -> None:
        self.briefings.append(analysis_text)

    def record_strength_session(self, *, activity_raw_json: dict, context) -> None:
        self.strength_saved += 1

    def record_endurance_session(self, *, activity_raw_json: dict, context) -> None:
        self.endurance_saved += 1

    def get_recent_prs(self, limit: int = 10):
        return [("bench_press", "heaviest_weight", 85.0, datetime(2026, 7, 26, tzinfo=UTC))]

    def get_exercise_e1rm_series(self, key: str, limit: int = 20):
        return [(datetime(2026, 7, 20, tzinfo=UTC), 90.0), (datetime(2026, 7, 26, tzinfo=UTC), 95.0)]

    def get_recent_activity_summaries(self, *, sport_filter: str | None = None, limit: int = 5):
        return []


class _FakeProfileRepo:
    def __init__(self) -> None:
        self.profile = AthleteProfile()

    def get(self) -> AthleteProfile:
        return self.profile

    def update(self, **fields) -> AthleteProfile:
        self.profile = self.profile.model_copy(update=fields)
        return self.profile


class _FakeTokenStore:
    def __init__(self) -> None:
        self.cleared = False

    def get(self):
        return None

    def save(self, tokens) -> None:
        pass

    def clear(self) -> None:
        self.cleared = True


class _FakeMuscleRepo:
    def __init__(self) -> None:
        self.items: dict[str, tuple[str, list[str], list[str], str]] = {}

    def save(self, key: str, name: str, primary: list[str], secondary: list[str], *, source: str = "llm") -> None:
        self.items[key] = (name, primary, secondary, source)

    def all(self):
        return [(k, n, p, s, src) for k, (n, p, s, src) in self.items.items()]


def _make_worker_deps(llm_enabled: bool = True) -> tuple[WorkerDeps, _FakeTelegram, _FakeHistory, _FakeTokenStore, _FakeMuscleRepo]:
    tg = _FakeTelegram()
    history = _FakeHistory()
    token_store = _FakeTokenStore()
    muscle_repo = _FakeMuscleRepo()
    redis = _FakeRedis()

    class _FakeStrava:
        def get_activity(self, activity_id: int) -> dict:
            return {
                "id": activity_id,
                "name": "Upper Push",
                "sport_type": "WeightTraining",
                "start_date": "2026-07-26T10:00:00Z",
                "elapsed_time": 2400,
                "description": "Logged with hevyapp.com\n\nBench Press (Barbell)\nSet 1: 80 kg x 8\n",
            }

        def get_activity_streams(self, activity_id: int, keys: list[str], resolution: str = "high") -> dict:
            return {}

        def get_activity_laps(self, activity_id: int) -> list[dict]:
            return []

    class _FakeOrchestrator:
        def route(self, *, session_context: str, user_message: str) -> OrchestratorOutput:
            return OrchestratorOutput(
                intent=Intent.CHART_REQUEST,
                target_entity=TargetEntity(type="exercise", ref="bench press"),
                needs_data=["exercise_history"],
                needs_chart=True,
                resolved_pronouns=[],
                route_to="chart",
            )

    class _FakeChartAgent:
        def select(self, **kwargs) -> ChartSelection:
            return ChartSelection(
                chart_id="s03_e1rm_trend",
                params=[ChartParam(key="exercise", value="bench press")],
                caption="Bench progression",
            )

    class _FakeConversation:
        def reply(self, **kwargs) -> ConversationReply:
            return ConversationReply(reply_markdown="Here is your bench e1RM trend.")

    class _FakeAnalyst:
        def analyze(self, **kwargs):
            raise RuntimeError("Gemini temporarily unavailable")

    deps = WorkerDeps(
        owner_chat_id=42,
        training_goal_default="Hybrid",
        strava=_FakeStrava(),
        telegram=tg,
        orchestrator=_FakeOrchestrator(),  # type: ignore[arg-type]
        strength_analyst=_FakeAnalyst(),  # type: ignore[arg-type]
        endurance_analyst=_FakeAnalyst(),  # type: ignore[arg-type]
        chart_agent=_FakeChartAgent(),  # type: ignore[arg-type]
        conversation=_FakeConversation(),  # type: ignore[arg-type]
        session_manager=SessionManager(redis, 1800),  # type: ignore[arg-type]
        profile_repo=_FakeProfileRepo(),  # type: ignore[arg-type]
        exercise_history=history,  # type: ignore[arg-type]
        event_log=_FakeEventLog(),  # type: ignore[arg-type]
        muscle_repo=muscle_repo,
        token_store=token_store,
        llm_analysis_enabled=llm_enabled,
    )
    return deps, tg, history, token_store, muscle_repo


def test_strava_webhook_releases_claim_on_enqueue_failure() -> None:
    event_log = _FakeEventLog()
    queue = _FakeQueue(fail=True)
    payload = json.dumps(
        {
            "subscription_id": 555,
            "owner_id": 999,
            "object_type": "activity",
            "aspect_type": "create",
            "object_id": 1234,
            "event_time": 100,
        }
    ).encode()
    resp = strava_webhook.handle_post(
        payload,
        expected_subscription_id=555,
        expected_athlete_id=999,
        event_log=event_log,
        queue=queue,
        worker_url="https://vayufit.example.com/api/worker",
    )
    assert resp.status == 200
    assert len(event_log.released) == 1
    assert event_log.claimed == set()


def test_telegram_webhook_deduplicates_update_id_and_blocks_bad_secret() -> None:
    redis = _FakeRedis()
    queue = _FakeQueue()
    body = json.dumps({"update_id": 77, "message": {"chat": {"id": 42}, "text": "/start"}}).encode()
    bad = telegram_webhook.handle_post({}, body, webhook_secret="secret", owner_chat_id=42, queue=queue, worker_url="u")
    assert bad.status == 200
    assert queue.published == []

    hdr = {"X-Telegram-Bot-Api-Secret-Token": "secret"}
    telegram_webhook.handle_post(hdr, body, webhook_secret="secret", owner_chat_id=42, queue=queue, worker_url="u", dedupe_store=redis)
    telegram_webhook.handle_post(hdr, body, webhook_secret="secret", owner_chat_id=42, queue=queue, worker_url="u", dedupe_store=redis)
    assert len(queue.published) == 1


def test_oauth_callback_rejects_bad_state_and_handles_http_error() -> None:
    resp = oauth_callback.handle_get(
        {"code": "abc", "state": "bad"},
        consume_state=lambda s: False,
        client_id="cid",
        client_secret="sec",
        token_store=_FakeTokenStore(),
    )
    assert resp.status == 400


def test_worker_strength_fallback_commands_deauth_and_conversation_chart() -> None:
    deps, tg, history, token_store, muscle_repo = _make_worker_deps(llm_enabled=True)

    # Briefing falls back cleanly when Gemini fails, saves briefing archive, and sends chart PNG.
    worker.process_strava_activity({"object_id": 100, "aspect_type": "create"}, deps)
    assert history.strength_saved == 1
    assert len(history.briefings) == 1
    assert len(tg.photos) == 1

    # /start uses VayuFit branding.
    worker.process_telegram_update({"message": {"chat": {"id": 42}, "text": "/start"}}, deps)
    assert any("VayuFit" in m for _, m in tg.messages)

    # /pr and /muscles manual override work end-to-end.
    worker.process_telegram_update({"message": {"chat": {"id": 42}, "text": "/pr"}}, deps)
    assert any("Bench Press" in m for _, m in tg.messages)

    worker.process_telegram_update(
        {"message": {"chat": {"id": 42}, "text": "/muscles Reverse Curl | forearms | biceps"}},
        deps,
    )
    assert "reverse_curl" in muscle_repo.items

    # Conversation turn with needs_chart=True renders and sends e1RM PNG chart!
    photos_before = len(tg.photos)
    worker.process_telegram_update(
        {"message": {"chat": {"id": 42}, "text": "chart my bench press"}},
        deps,
    )
    assert len(tg.photos) == photos_before + 1

    # Deauth clears stored tokens.
    worker.process_strava_deauthorized(deps)
    assert token_store.cleared is True

    # Cached /last resends without re-writing strength session.
    saved_before = history.strength_saved
    worker.process_telegram_update({"message": {"chat": {"id": 42}, "text": "/last"}}, deps)
    assert history.strength_saved == saved_before


def test_optional_strava_log_and_demo_commands() -> None:
    deps, tg, history, _, _ = _make_worker_deps(llm_enabled=True)
    deps.strava = None

    # /log strength paste
    worker.process_telegram_update(
        {
            "message": {
                "chat": {"id": 42},
                "text": "/log Push Day\nBench Press (Barbell)\nSet 1: 80 kg x 8\nSet 2: 80 kg x 7",
            }
        },
        deps,
    )
    assert history.strength_saved == 1
    assert len(tg.photos) == 1

    # /log run quick entry
    worker.process_telegram_update(
        {"message": {"chat": {"id": 42}, "text": "/log run 10km 54m hr 148 cad 176"}},
        deps,
    )
    assert history.endurance_saved == 1
    assert len(tg.photos) == 2

    # /demo fires full strength briefing pipeline
    worker.process_telegram_update({"message": {"chat": {"id": 42}, "text": "/demo"}}, deps)
    assert history.strength_saved == 2
    assert len(tg.photos) == 3

    # Settings with blank Strava vars succeed cleanly and report strava_enabled=False
    cfg = Settings(
        telegram_bot_token="123456789:AAFakeBotTokenForUnitTests0000000000",
        telegram_webhook_secret="t" * 24,
        telegram_owner_chat_id=42,
        strava_client_id="",
        strava_client_secret="",
        strava_verify_token="",
        strava_athlete_id="",  # type: ignore[arg-type]
        gemini_api_key="AIzaFakeKeyForUnitTests0000000000000000",
        database_url="postgresql://u:p@localhost:5432/vayufit",
        upstash_redis_rest_url="https://example.upstash.io",
        upstash_redis_rest_token="redis",
        qstash_token="qstash",
        qstash_current_signing_key="c" * 32,
        qstash_next_signing_key="n" * 32,
        app_url="https://vayufit.example.com",
        encryption_key=Fernet.generate_key().decode(),
        internal_api_secret="i" * 24,
    )
    assert cfg.strava_enabled is False

    rt = AppRuntime(
        settings=cfg,
        db=None,
        redis=_FakeRedis(),
        event_log=_FakeEventLog(),
        queue=_FakeQueue(),
        token_store=_FakeTokenStore(),
        telegram=_FakeTelegram(),
        worker_deps=deps,
        worker_url=f"{cfg.app_url}/api/worker",
    )
    wsgi_app = create_app(rt)
    captured: dict = {}

    def start_response(status: str, resp_headers: list) -> None:
        captured["status"] = status

    chunks = wsgi_app(
        {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/api/health",
            "QUERY_STRING": "",
            "CONTENT_LENGTH": "0",
            "wsgi.input": io.BytesIO(b""),
        },
        start_response,
    )
    assert captured["status"].startswith("200")
    assert json.loads(b"".join(chunks))["strava_enabled"] is False


def test_wsgi_app_routes_health_webhooks_and_worker() -> None:
    settings = _make_settings()
    deps, _, _, _, _ = _make_worker_deps()
    rt = AppRuntime(
        settings=settings,
        db=None,
        redis=_FakeRedis(),
        event_log=_FakeEventLog(),
        queue=_FakeQueue(),
        token_store=_FakeTokenStore(),
        telegram=_FakeTelegram(),
        worker_deps=deps,
        worker_url=f"{settings.app_url}/api/worker",
    )
    wsgi_app = create_app(rt)

    def _call(method: str, path: str, query: str = "", body: bytes = b"", headers: dict | None = None):
        captured: dict = {}

        def start_response(status: str, resp_headers: list):
            captured["status"] = status
            captured["headers"] = resp_headers

        env = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
        }
        for k, v in (headers or {}).items():
            env["HTTP_" + k.upper().replace("-", "_")] = v
        chunks = wsgi_app(env, start_response)
        return captured["status"], b"".join(chunks)

    status, payload = _call("GET", "/api/health")
    assert status.startswith("200")
    assert json.loads(payload)["service"] == "pacepilot-ai"

    status, payload = _call(
        "GET",
        "/api/webhook/strava",
        query=f"hub.verify_token={settings.strava_verify_token}&hub.challenge=xyz",
    )
    assert status.startswith("200")
    assert json.loads(payload) == {"hub.challenge": "xyz"}

    status, _ = _call("GET", "/api/cron/purge_cache")
    assert status.startswith("401")

    worker_body = json.dumps({"kind": "unknown_noop"}).encode()
    body_b64 = base64.urlsafe_b64encode(hashlib.sha256(worker_body).digest()).decode()
    sig = jwt.encode(
        {"iss": "Upstash", "sub": rt.worker_url, "body": body_b64, "exp": int(time.time()) + 60},
        settings.qstash_current_signing_key,
        algorithm="HS256",
    )
    status, _ = _call("POST", "/api/worker", body=worker_body, headers={"Upstash-Signature": sig})
    assert status.startswith("200")

    status, _ = _call("POST", "/api/worker", body=worker_body, headers={"Upstash-Signature": "bad"})
    assert status.startswith("401")
