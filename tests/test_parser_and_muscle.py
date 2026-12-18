from __future__ import annotations

from pathlib import Path

from app.metrics.muscle_mapping import muscle_groups_for, normalize_exercise_name
from app.metrics.muscle_resolver import MuscleMapResolver
from app.models.agent_io import ExerciseMuscleClassification
from app.models.enums import SetType
from app.parsers.hevy_strava_description import parse_hevy_strava_description


def test_parse_real_hevy_fixture_drops_footer_and_notes() -> None:
    text = (Path(__file__).parent / "fixtures" / "hevy_sample_01.txt").read_text(encoding="utf-8")
    workout = parse_hevy_strava_description(text, "Upper Body")

    assert len(workout.exercises) == 2
    assert workout.exercises[0].exercise_name == "Shoulder Press (Dumbbell)"
    assert len(workout.exercises[0].sets) == 2
    assert workout.exercises[1].sets[1].set_type == SetType.FAILURE
    assert any("Personal note without sets" in w for w in workout.parser_warnings)


def test_parser_handles_lbs_tags_and_missing_prefix() -> None:
    desc = "Bench Press (Barbell)\n135 lb x 10 (warm up)\n200lbs x 5 (drop set)\n"
    parsed = parse_hevy_strava_description(desc, "Push")
    assert len(parsed.exercises) == 1
    assert abs(parsed.exercises[0].sets[0].weight_kg - 61.23) < 0.05
    assert parsed.exercises[0].sets[0].set_type == SetType.WARMUP
    assert parsed.exercises[0].sets[1].set_type == SetType.DROPSET


def test_muscle_mapping_normalizes_synonyms_and_qualifiers() -> None:
    assert normalize_exercise_name("Bench Press (Barbell)") == "bench_press"
    weights, found = muscle_groups_for("Triceps Rope Pushdown (Cable)")
    assert found is True
    assert weights == {"triceps": 1.0}

    weights_incl, found_incl = muscle_groups_for("Incline Bench Press (Dumbbell)")
    assert found_incl is True
    assert "chest" in weights_incl


class _FakeMuscleRepo:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[list[str], list[str]]] = {}

    def get(self, exercise_key: str) -> tuple[list[str], list[str]] | None:
        return self.rows.get(exercise_key)

    def save(self, exercise_key: str, display_name: str, primary: list[str], secondary: list[str], *, source: str = "llm") -> None:
        self.rows[exercise_key] = (primary, secondary)


class _FakeGemini:
    def __init__(self, result: ExerciseMuscleClassification) -> None:
        self.result = result
        self.calls = 0

    def generate_structured(self, **kwargs):
        self.calls += 1
        return self.result


def test_muscle_resolver_caches_and_filters_invalid_groups() -> None:
    repo = _FakeMuscleRepo()
    gemini = _FakeGemini(
        ExerciseMuscleClassification(primary=["back", "made_up_muscle"], secondary=["biceps"], confidence=0.85)
    )
    resolver = MuscleMapResolver(repo, gemini, "gemini-test")  # type: ignore[arg-type]

    weights, found = resolver("Pendlay Seal Widget")
    assert found is True
    assert weights == {"back": 1.0, "biceps": 0.5}
    assert gemini.calls == 1

    # Second call hits in-memory cache; new instance hits Postgres cache.
    assert resolver("Pendlay Seal Widget")[1] is True
    resolver_cold = MuscleMapResolver(repo, gemini=None, model=None)
    assert resolver_cold("Pendlay Seal Widget") == ({"back": 1.0, "biceps": 0.5}, True)
    assert gemini.calls == 1
