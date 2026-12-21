"""Composition root wiring live infrastructure clients from `Settings`."""

from __future__ import annotations

from app.agents.chart_agent import ChartAgent
from app.agents.conversation import ConversationAgent
from app.agents.endurance_analyst import EnduranceAnalystAgent
from app.agents.orchestrator import OrchestratorAgent
from app.agents.strength_analyst import StrengthAnalystAgent
from app.clients.gemini import DailyCallCounter, GeminiClient
from app.clients.strava import StravaClient
from app.clients.telegram import TelegramClient
from app.config import Settings
from app.memory.session import SessionManager
from app.metrics.muscle_resolver import MuscleMapResolver
from app.security.crypto import TokenCipher
from app.storage.db import Database
from app.storage.event_log import EventLog
from app.storage.exercise_history import ExerciseHistoryRepo
from app.storage.muscle_map import LearnedMuscleMapRepo
from app.storage.oauth_tokens import PostgresTokenStore
from app.storage.profile import ProfileRepo
from app.storage.queue import QStashQueue
from app.storage.redis import UpstashRedis
from app.storage.redis_lock import RedisLock
from app.web.worker import WorkerDeps


def build_database(settings: Settings) -> Database:
    return Database(settings.database_url)


def build_redis(settings: Settings) -> UpstashRedis:
    return UpstashRedis(settings.upstash_redis_rest_url, settings.upstash_redis_rest_token)


def build_queue(settings: Settings) -> QStashQueue:
    return QStashQueue(settings.qstash_token)


def build_token_store(settings: Settings, db: Database) -> PostgresTokenStore:
    return PostgresTokenStore(db, TokenCipher(settings.encryption_key))


def build_strava_client(
    settings: Settings,
    db: Database,
    redis: UpstashRedis,
    token_store: PostgresTokenStore | None = None,
) -> StravaClient:
    store = token_store or build_token_store(settings, db)
    return StravaClient(
        client_id=settings.strava_client_id,
        client_secret=settings.strava_client_secret,
        api_base=settings.strava_api_base,
        token_store=store,
        lock_factory=lambda: RedisLock(redis, "lock:strava_token_refresh"),
    )


def build_gemini_client(settings: Settings, redis: UpstashRedis) -> GeminiClient:
    from google import genai

    runner = genai.Client(api_key=settings.gemini_api_key)
    counter = DailyCallCounter(redis, settings.gemini_daily_call_cap)
    return GeminiClient(runner, counter)


def build_worker_deps(
    settings: Settings,
    *,
    db: Database | None = None,
    redis: UpstashRedis | None = None,
    telegram: TelegramClient | None = None,
    token_store: PostgresTokenStore | None = None,
) -> WorkerDeps:
    database = db or build_database(settings)
    redis_client = redis or build_redis(settings)
    tg = telegram or TelegramClient(settings.telegram_bot_token)
    store = token_store or build_token_store(settings, database)
    gemini = build_gemini_client(settings, redis_client)
    muscle_repo = LearnedMuscleMapRepo(database)

    strava = (
        build_strava_client(settings, database, redis_client, token_store=store)
        if settings.strava_enabled
        else None
    )

    return WorkerDeps(
        owner_chat_id=settings.telegram_owner_chat_id,
        training_goal_default=settings.training_goal,
        strava=strava,
        telegram=tg,
        orchestrator=OrchestratorAgent(gemini, settings.gemini_model_orchestrator),
        strength_analyst=StrengthAnalystAgent(gemini, settings.gemini_model_analyst),
        endurance_analyst=EnduranceAnalystAgent(gemini, settings.gemini_model_analyst),
        chart_agent=ChartAgent(gemini, settings.gemini_model_orchestrator),
        conversation=ConversationAgent(gemini, settings.gemini_model_conversation),
        session_manager=SessionManager(redis_client, settings.session_ttl_seconds),
        profile_repo=ProfileRepo(database),
        exercise_history=ExerciseHistoryRepo(database, cache_ttl_days=settings.strava_cache_ttl_days),
        event_log=EventLog(database),
        muscle_resolver=MuscleMapResolver(muscle_repo, gemini, settings.gemini_model_orchestrator),
        muscle_repo=muscle_repo,
        token_store=store,
        db=database,
        llm_analysis_enabled=settings.strava_llm_analysis_enabled,
        briefing_min_duration_seconds=settings.briefing_min_duration_seconds,
        briefing_min_distance_meters=settings.briefing_min_distance_meters,
    )
