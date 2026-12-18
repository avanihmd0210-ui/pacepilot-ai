"""Safe UTF-8 loader for versioned `.md` prompt templates."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@lru_cache
def _read_template(name: str) -> str:
    path = _PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8")


def load_prompt(name: str, **placeholders: str) -> str:
    """Substitute `{key}` placeholders without breaking on literal JSON braces."""
    template = _read_template(name)

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in placeholders:
            return str(placeholders[key])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, template)
