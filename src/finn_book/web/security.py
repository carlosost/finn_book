"""Local-app protections: DNS rebinding (Host), CSRF (Origin + JSON) and a strict CSP."""

from collections.abc import Sequence

from flask import Flask, Response, abort, request

from finn_book.config import Settings

MAX_REQUEST_BYTES = 72 * 1024 * 1024  # a 50 MB restore file is about 67 MB as base64


def install(server: Flask, settings: Settings, script_hashes: Sequence[str]) -> None:
    hosts = settings.allowed_hosts
    server.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    policy = "; ".join(
        (
            "default-src 'self'",
            f"script-src 'self' {' '.join(script_hashes)}",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )

    @server.before_request
    def check_request() -> None:
        host = request.headers.get("Host", "").lower()
        if host not in hosts:
            abort(403, "Host não permitido.")
        if request.method in ("GET", "HEAD"):
            return
        if request.headers.get("Origin", "").lower() != f"http://{host}":
            abort(403, "Origem não permitida.")
        if request.mimetype != "application/json":
            abort(415)

    @server.after_request
    def add_headers(response: Response) -> Response:
        response.headers["Content-Security-Policy"] = policy
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.path == "/" or request.path.startswith(("/_dash-layout", "/_dash-update-component")):
            response.headers["Cache-Control"] = "no-store"
        return response
