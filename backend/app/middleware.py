"""HTTP middleware that only adds response headers.

The request logger lives in app.logging_config next to the log formats it uses.
"""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityHeadersMiddleware:
    """Add the security headers to every HTTP response.

    Pure ASGI on purpose: BaseHTTPMiddleware runs the route in a child task,
    which stops ContextVar values (the request and user ids used by the
    logger) from flowing back to the outer request-logging middleware.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Behind Vercel/nginx/Traefik the app sees http, so trust the proxy header.
        is_https = (
            scope.get("scheme") == "https"
            or Headers(scope=scope).get("x-forwarded-proto", "").split(",")[0].strip() == "https"
        )

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for header, value in SECURITY_HEADERS.items():
                    headers.setdefault(header, value)
                if is_https:
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            await send(message)

        await self.app(scope, receive, send_with_headers)
