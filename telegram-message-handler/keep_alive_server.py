from __future__ import annotations

import http.server
import json
import logging
import os
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

HealthCheckFn = Callable[[], tuple[bool, dict[str, Any]]]


class ReusableThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_handler(
    health_check: HealthCheckFn | None,
    info_provider: HealthCheckFn | None,
) -> type[http.server.BaseHTTPRequestHandler]:
    class HealthCheckHandler(http.server.BaseHTTPRequestHandler):
        """Risponde a GET e HEAD (UptimeRobot, Render, /info) riflettendo lo stato reale."""

        def setup(self) -> None:
            super().setup()
            self.request.settimeout(5.0)

        def _evaluate(self) -> tuple[int, bytes]:
            route = self.path.split("?", 1)[0].rstrip("/") or "/"
            if route == "/info":
                provider = info_provider or health_check
                pretty = True
            else:
                provider = health_check
                pretty = False

            if provider is None:
                payload = {"status": "ok"}
                body = json.dumps(payload, indent=2 if pretty else None).encode("utf-8")
                return 200, body

            try:
                healthy, payload = provider()
            except Exception as exc:
                logger.error("Errore durante endpoint %s: %s", route, exc)
                err_body = json.dumps(
                    {"status": "error", "detail": str(exc)},
                    indent=2 if pretty else None,
                ).encode("utf-8")
                return 503, err_body

            status_code = 200 if healthy else 503
            body = json.dumps(
                payload,
                ensure_ascii=False,
                indent=2 if pretty else None,
            ).encode("utf-8")
            return status_code, body

        def do_GET(self) -> None:
            status_code, body = self._evaluate()
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_HEAD(self) -> None:
            """Endpoint ottimizzato per ping UptimeRobot."""
            status_code, body = self._evaluate()
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            # Disabilita log per ogni ping UptimeRobot
            return

    return HealthCheckHandler


def start_web_server(
    *,
    health_check: HealthCheckFn | None = None,
    info_provider: HealthCheckFn | None = None,
    port: int | None = None,
) -> tuple[ReusableThreadingHTTPServer, threading.Thread]:
    """Avvia il server HTTP healthcheck in un thread daemon dedicato."""
    resolved_port = int(os.environ.get("PORT", 8080)) if port is None else port
    handler_cls = _make_handler(health_check, info_provider)
    httpd = ReusableThreadingHTTPServer(("", resolved_port), handler_cls)
    actual_port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="healthcheck-http")
    thread.start()
    logger.info("Server HTTP healthcheck avviato sulla porta %d", actual_port)
    return httpd, thread
