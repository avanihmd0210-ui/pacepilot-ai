# VayuFit Exercise Muscle-Group Classifier

Classify the strength exercise below into primary and secondary muscle groups using **only** names from the allowed list.

## Allowed Muscle Groups
{allowed_groups}

## Exercise Name
{exercise_name}

Rules:
- Put prime movers in `primary` and meaningful synergists in `secondary` (no overlap).
- Do not invent new group names.
- Provide `confidence` between `0.0` and `1.0`. Use `< 0.4` if the name is ambiguous or not an exercise.

Return JSON matching `ExerciseMuscleClassification`.
