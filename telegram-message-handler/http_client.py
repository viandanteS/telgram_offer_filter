from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_STALE_TRANSPORT_ERRORS = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.ConnectError,
    httpx.PoolTimeout,
)


class HttpClientManager:
    """Gestisce un `httpx.AsyncClient` condiviso con auto-recovery su connessioni stantie."""

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        follow_redirects: bool = False,
        headers: dict[str, str] | None = None,
        keepalive_expiry: float = 20.0,
        max_connections: int = 20,
        max_keepalive_connections: int = 10,
    ) -> None:
        self._timeout = timeout
        self._follow_redirects = follow_redirects
        self._headers = dict(headers) if headers else None
        self._limits = httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
        )
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=self._follow_redirects,
            headers=self._headers,
            limits=self._limits,
        )

    async def get_client(self) -> httpx.AsyncClient:
        """Restituisce il client attivo oppure ne crea uno nuovo se chiuso/assente."""
        client = self._client
        if client is not None and not client.is_closed:
            return client

        async with self._lock:
            if self._client is None or self._client.is_closed:
                self._client = self._build_client()
            return self._client

    async def reset(self) -> None:
        """Chiude e scarta il connection pool corrente."""
        async with self._lock:
            old_client = self._client
            self._client = None

        if old_client is not None and not old_client.is_closed:
            try:
                await old_client.aclose()
            except Exception as exc:
                logger.debug("Errore ignorato durante chiusura client HTTP: %s", exc)

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Esegue una richiesta HTTP rigenerando il pool una volta se la connessione è stantia."""
        client = await self.get_client()
        try:
            return await client.request(method, url, **kwargs)
        except _STALE_TRANSPORT_ERRORS as exc:
            logger.warning(
                "Errore trasporto HTTP (%s) su %s %s: rigenero il pool e ritento.",
                type(exc).__name__,
                method,
                url,
            )
            await self.reset()
            fresh_client = await self.get_client()
            return await fresh_client.request(method, url, **kwargs)

    async def close(self) -> None:
        """Chiude il client HTTP allo shutdown del servizio."""
        await self.reset()
