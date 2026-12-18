from __future__ import annotations

import contextlib
import time
from types import SimpleNamespace

import httpx
import pytest

from app.agents.chart_agent import VALID_CHART_IDS, ChartAgent
from app.agents.orchestrator import OrchestratorAgent
from app.clients.gemini import DailyCallCounter, GeminiClient, GeminiDailyCapExceeded
from app.clients.strava import StravaClient, StravaTokens
from app.clients.telegram import TelegramClient
from app.memory.session import SessionManager, contains_pronoun, soft_confirmation_prefix
from app.models.agent_io import ChartSelection, OrchestratorOutput
from app.models.enums import FocusType, Intent
from app.models.session import FocusRef


class _MemRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value

    def delete(self, key: str) -> None:
        self.data.pop(key, None)

    def incr(self, key: str) -> int:
        val = int(self.data.get(key, "0")) + 1
        self.data[key] = str(val)
        return val

    def expire(self, key: str, seconds: int) -> None:
        pass


class _MemTokenStore:
    def __init__(self, tokens: StravaTokens) -> None:
        self.tokens = tokens
        self.saved = 0

    def get(self) -> StravaTokens:
        return self.tokens

    def save(self, tokens: StravaTokens) -> None:
        self.tokens = tokens
        self.saved += 1


def test_strava_client_refreshes_retries_429_and_paginates() -> None:
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={"access_token": "new-access", "refresh_token": "new-refresh", "expires_at": int(time.time()) + 3600},
            )
        if request.url.path == "/api/v3/athlete":
            attempts["count"] += 1
            if attempts["count"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(
                200,
                headers={"X-RateLimit-Limit": "200,2000", "X-RateLimit-Usage": "5,20"},
                json={"id": 123},
            )
        if request.url.path == "/api/v3/athlete/activities":
            page = request.url.params.get("page")
            if page == "1":
                return httpx.Response(200, json=[{"id": 1}, {"id": 2}])
            return httpx.Response(200, json=[{"id": 3}])
        return httpx.Response(404)

    store = _MemTokenStore(StravaTokens(access_token="old", refresh_token="r", expires_at=1))
    client = StravaClient(
        client_id="cid",
        client_secret="sec",
        api_base="https://www.strava.com/api/v3",
        token_store=store,
        lock_factory=lambda: contextlib.nullcontext(),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep_fn=lambda _: None,
    )
    assert client.get_athlete() == {"id": 123}
    assert store.saved == 1
    assert client.rate_limit.usage_15min == 5
    all_acts = client.list_all_activities(per_page=2)
    assert [a["id"] for a in all_acts] == [1, 2, 3]


def test_gemini_daily_cap_and_array_of_objects_schemas() -> None:
    redis = _MemRedis()
    counter = DailyCallCounter(redis, cap=1)  # type: ignore[arg-type]

    class _FakeModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(
                parsed=OrchestratorOutput(
                    intent=Intent.HISTORY_QUERY,
                    target_entity=None,
                    needs_data=["none"],
                    needs_chart=False,
                    resolved_pronouns=[],
                    route_to="conversation",
                )
            )

    client = GeminiClient(SimpleNamespace(models=_FakeModels()), counter)
    schema = OrchestratorOutput.model_json_schema()
    assert "additionalProperties" not in str(schema)
    assert "additionalProperties" not in str(ChartSelection.model_json_schema())

    orch = OrchestratorAgent(client, "gemini-test")
    assert orch.route(session_context="", user_message="hi").intent == Intent.HISTORY_QUERY
    # Second call hits cap; orchestrator degrades cleanly instead of raising.
    assert orch.route(session_context="", user_message="hi").intent == Intent.UNCLEAR

    with pytest.raises(GeminiDailyCapExceeded):
        counter.check_and_increment()

    chart_agent = ChartAgent(client, "gemini-test")
    assert len(VALID_CHART_IDS) == 24
    sel = chart_agent.select(
        session_context="",
        available_data_keys_json="[]",
        trigger_reason="test",
        default_chart_id="s01_volume_by_muscle",
    )
    assert sel.chart_id == "s01_volume_by_muscle"


def test_telegram_client_400_fallback_and_get_me() -> None:
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        if request.url.path.endswith("/sendMessage"):
            body = json.loads(request.content)
            calls.append(body)
            if len(calls) == 1:
                return httpx.Response(200, json={"ok": False, "error_code": 400})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 10}})
        if request.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "username": "VayuFitBot"}})
        return httpx.Response(404)

    tg = TelegramClient("token", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    resp = tg.send_message(42, "<b>hello</b>")
    assert resp["ok"] is True
    assert "parse_mode" not in calls[1]
    assert calls[1]["text"] == "hello"
    assert tg.get_me()["result"]["username"] == "VayuFitBot"


def test_session_memory_lifecycle_and_pronouns() -> None:
    redis = _MemRedis()
    mgr = SessionManager(redis, ttl_seconds=1800)  # type: ignore[arg-type]
    focus = FocusRef(type=FocusType.WORKOUT, ref="123", label="Upper Body", set_at=time.time(), set_by="briefing")
    state, is_new = mgr.get_or_create(42, fallback_focus=focus)
    assert is_new is True
    assert contains_pronoun("how was it?") is True
    assert soft_confirmation_prefix(focus).startswith("Picking up on your Upper Body")
    mgr.save(state)
    loaded, is_new_2 = mgr.get_or_create(42)
    assert is_new_2 is False
    assert loaded.focus is not None and loaded.focus.ref == "123"
    mgr.forget(42)
    assert mgr.load(42) is None
