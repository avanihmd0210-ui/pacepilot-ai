"""WSGI request/response adapter for Vercel's Python runtime and local Gunicorn."""

from __future__ import annotations

from urllib.parse import parse_qsl

from app.web.types import WebResponse

_STATUS_PHRASES: dict[int, str] = {
    200: "OK",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    500: "Internal Server Error",
    502: "Bad Gateway",
}


def read_body(environ: dict) -> bytes:
    try:
        content_length = int(environ.get("CONTENT_LENGTH") or 0)
    except (TypeError, ValueError):
        content_length = 0
    if content_length <= 0:
        return b""
    return environ["wsgi.input"].read(content_length)


def read_headers(environ: dict) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in environ.items():
        if key.startswith("HTTP_"):
            headers[key[5:].replace("_", "-").title()] = str(value)
    if "CONTENT_TYPE" in environ:
        headers["Content-Type"] = str(environ["CONTENT_TYPE"])
    if "CONTENT_LENGTH" in environ:
        headers["Content-Length"] = str(environ["CONTENT_LENGTH"])
    return headers


def read_query(environ: dict) -> dict[str, str]:
    return dict(parse_qsl(environ.get("QUERY_STRING", "")))


def wsgi_response(response: WebResponse, start_response) -> list[bytes]:
    status_line = f"{response.status} {_STATUS_PHRASES.get(response.status, '')}".strip()
    headers = [("Content-Type", response.content_type), *response.headers.items()]
    start_response(status_line, headers)
    return [response.body]
