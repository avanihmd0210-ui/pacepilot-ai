"""Deterministic Telegram HTML renderer: escape -> convert -> sanitize -> balance -> chunk.

LLM output is restricted to a safe Markdown subset (`**bold**`, `*italic*`,
`` `code` ``, `- ` bullets) and never sent directly as raw HTML.
"""

from __future__ import annotations

import re

MESSAGE_LIMIT = 4096
CAPTION_LIMIT = 1024

ALLOWED_TAGS: dict[str, frozenset[str]] = {
    "b": frozenset(),
    "strong": frozenset(),
    "i": frozenset(),
    "em": frozenset(),
    "u": frozenset(),
    "ins": frozenset(),
    "s": frozenset(),
    "strike": frozenset(),
    "del": frozenset(),
    "span": frozenset({"class"}),
    "tg-spoiler": frozenset(),
    "a": frozenset({"href"}),
    "code": frozenset({"class"}),
    "pre": frozenset(),
    "blockquote": frozenset({"expandable"}),
    "tg-emoji": frozenset({"emoji-id"}),
}

_TOKEN_RE = re.compile(r"<[^>]+>|[^<]+")
_TAG_RE = re.compile(r"^<(/?)([a-zA-Z-]+)((?:\s+[^>]*)?)>$")
_ATTR_RE = re.compile(r'([a-zA-Z-]+)\s*=\s*"([^"]*)"')
_INLINE_RE = re.compile(
    r"(?P<bold>\*\*(?P<bold_text>.+?)\*\*)"
    r"|(?P<italic>(?<!\*)\*(?P<italic_text>[^*]+?)\*(?!\*))"
    r"|(?P<code>`(?P<code_text>[^`]+?)`)"
)
_BULLET_RE = re.compile(r"^[-*]\s+(.*)$")
_UNESCAPED_RE = re.compile(r"&(?!amp;|lt;|gt;|#\d+;|\w+;)|<|>")


def escape_html_text(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _render_inline(text: str) -> str:
    parts: list[str] = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        parts.append(escape_html_text(text[pos : match.start()]))
        if match.group("bold") is not None:
            parts.append(f"<b>{escape_html_text(match.group('bold_text'))}</b>")
        elif match.group("italic") is not None:
            parts.append(f"<i>{escape_html_text(match.group('italic_text'))}</i>")
        elif match.group("code") is not None:
            parts.append(f"<code>{escape_html_text(match.group('code_text'))}</code>")
        pos = match.end()
    parts.append(escape_html_text(text[pos:]))
    return "".join(parts)


def markdown_to_telegram_html(markdown: str) -> str:
    lines = markdown.replace("\r\n", "\n").split("\n")
    rendered: list[str] = []
    for line in lines:
        bullet = _BULLET_RE.match(line.strip())
        if bullet:
            rendered.append(f"• {_render_inline(bullet.group(1))}")
        else:
            rendered.append(_render_inline(line))
    return "\n".join(rendered)


def _parse_tag(token: str) -> tuple[bool, str, dict[str, str]] | None:
    match = _TAG_RE.match(token)
    if not match:
        return None
    is_closing = bool(match.group(1))
    name = match.group(2).lower()
    attrs = dict(_ATTR_RE.findall(match.group(3) or ""))
    return is_closing, name, attrs


def _filter_attrs(tag: str, attrs: dict[str, str]) -> dict[str, str]:
    allowed = ALLOWED_TAGS.get(tag, frozenset())
    filtered = {k: v for k, v in attrs.items() if k in allowed}
    if tag == "span" and filtered.get("class") != "tg-spoiler":
        filtered.pop("class", None)
    return filtered


def _open_tag(tag: str, attrs: dict[str, str]) -> str:
    if not attrs:
        return f"<{tag}>"
    attr_str = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    return f"<{tag} {attr_str}>"


def sanitize_telegram_html(html: str) -> str:
    out: list[str] = []
    stack: list[str] = []
    for token in _TOKEN_RE.findall(html):
        parsed = _parse_tag(token)
        if parsed is None:
            out.append(escape_html_text(token) if _UNESCAPED_RE.search(token) else token)
            continue

        is_closing, tag, attrs = parsed
        if tag not in ALLOWED_TAGS:
            continue

        if is_closing:
            if tag in stack:
                while stack and stack[-1] != tag:
                    out.append(f"</{stack.pop()}>")
                if stack:
                    out.append(f"</{stack.pop()}>")
        else:
            out.append(_open_tag(tag, _filter_attrs(tag, attrs)))
            stack.append(tag)

    while stack:
        out.append(f"</{stack.pop()}>")
    return "".join(out)


def _find_split(text: str, budget: int) -> int:
    if budget <= 0:
        return 0
    window = text[:budget]
    para = window.rfind("\n\n")
    if para > 0:
        return para + 2
    newline = window.rfind("\n")
    if newline > 0:
        return newline + 1
    space = window.rfind(" ")
    if space > 0:
        return space + 1
    return budget


def chunk_html(html: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    if not html:
        return []
    if len(html) <= limit:
        return [html]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    stack: list[tuple[str, dict[str, str]]] = []

    def _flush() -> None:
        nonlocal current, current_len
        for tag, _ in reversed(stack):
            current.append(f"</{tag}>")
        chunks.append("".join(current))
        current = [_open_tag(tag, attrs) for tag, attrs in stack]
        current_len = sum(len(part) for part in current)

    for token in _TOKEN_RE.findall(html):
        parsed = _parse_tag(token)
        if parsed is not None:
            is_closing, tag, attrs = parsed
            closing_reserve = sum(len(f"</{t}>") for t, _ in stack)
            if current_len + len(token) + closing_reserve > limit and current:
                _flush()
            current.append(token)
            current_len += len(token)
            if is_closing:
                if stack and stack[-1][0] == tag:
                    stack.pop()
            else:
                stack.append((tag, attrs))
            continue

        remaining = token
        while remaining:
            closing_reserve = sum(len(f"</{t}>") for t, _ in stack)
            budget = limit - current_len - closing_reserve
            if len(remaining) <= budget:
                current.append(remaining)
                current_len += len(remaining)
                break
            split_at = _find_split(remaining, budget)
            if split_at <= 0:
                _flush()
                continue
            current.append(remaining[:split_at])
            current_len += split_at
            remaining = remaining[split_at:]
            _flush()

    if current:
        for tag, _ in reversed(stack):
            current.append(f"</{tag}>")
        chunks.append("".join(current))

    return [c for c in chunks if c]


def chunk_caption(html: str, limit: int = CAPTION_LIMIT) -> list[str]:
    return chunk_html(html, limit=limit)


def strip_all_tags(html: str) -> str:
    return "".join(token for token in _TOKEN_RE.findall(html) if _parse_tag(token) is None)


def render_message(markdown: str) -> list[str]:
    html = markdown_to_telegram_html(markdown)
    safe = sanitize_telegram_html(html)
    return chunk_html(safe)
