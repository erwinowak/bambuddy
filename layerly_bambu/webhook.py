"""
layerly_bambu.webhook
~~~~~~~~~~~~~~~~~~~~~
Async event dispatcher that delivers printer telemetry to layerly.cloud.

Design goals
------------
* **Non-blocking** — the caller's MQTT thread is never delayed by HTTP latency.
* **Resilient** — events are buffered in memory; delivery is retried with
  exponential back-off when layerly.cloud is temporarily unreachable.
* **Efficient** — high-frequency state updates are sampled (every N-th event);
  alerts and print-lifecycle events bypass sampling and are always delivered.
* **Observable** — counters for delivered / dropped / retried events are
  accessible via :attr:`WebhookDispatcher.stats`.

Usage::

    from layerly_bambu.webhook import WebhookDispatcher, EventKind
    from layerly_bambu.config import LayerlyCloudConfig

    cfg = LayerlyCloudConfig(api_key="lyr_...", base_url="https://layerly.cloud")
    async with WebhookDispatcher(cfg) as dispatcher:
        await dispatcher.enqueue(payload, kind=EventKind.STATE)
        await dispatcher.enqueue(alert_payload, kind=EventKind.ALERT)
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

import httpx

from .config import LayerlyCloudConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Event classification
# ---------------------------------------------------------------------------


class EventKind(Enum):
    """Classification of outbound events — controls sampling behaviour."""

    STATE = auto()          # Regular telemetry update (subject to sample_rate)
    ALERT = auto()          # HMS alert — always delivered immediately
    PRINT_START = auto()    # Print started — always delivered
    PRINT_END = auto()      # Print finished or failed — always delivered
    DISCOVERY = auto()      # Printer discovered on network
    CONNECTION = auto()     # Printer connected / disconnected


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


@dataclass
class DispatchStats:
    """Running counters for monitoring dispatcher health."""

    enqueued: int = 0
    delivered: int = 0
    retried: int = 0
    dropped: int = 0
    queue_overflow: int = 0

    def to_dict(self) -> dict:
        return {
            "enqueued": self.enqueued,
            "delivered": self.delivered,
            "retried": self.retried,
            "dropped": self.dropped,
            "queue_overflow": self.queue_overflow,
        }


# ---------------------------------------------------------------------------
# Internal queued item
# ---------------------------------------------------------------------------


@dataclass
class _QueuedEvent:
    payload: dict
    kind: EventKind
    attempts: int = 0
    enqueued_at: float = field(default_factory=time.monotonic)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------


class WebhookDispatcher:
    """
    Async context manager that maintains a background delivery loop.

    Events are placed on an in-memory queue by :meth:`enqueue` (O(1), never
    blocks the caller).  A single background task drains the queue, sending
    one HTTP POST per event.  On failure the event is re-queued up to
    ``config.max_retries`` times with exponential back-off.

    Parameters
    ----------
    config : LayerlyCloudConfig
        Layerly.cloud connection settings.
    """

    _PRIORITY_KINDS = {EventKind.ALERT, EventKind.PRINT_START, EventKind.PRINT_END, EventKind.CONNECTION}

    def __init__(self, config: LayerlyCloudConfig):
        self._cfg = config
        self._queue: asyncio.Queue[_QueuedEvent] = asyncio.Queue(maxsize=config.max_queue_size)
        self._stats = DispatchStats()
        self._worker_task: asyncio.Task | None = None
        self._http: httpx.AsyncClient | None = None
        self._sample_counter: dict[str, int] = {}   # serial → count since last send

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "WebhookDispatcher":
        self._http = httpx.AsyncClient(timeout=self._cfg.http_timeout)
        self._worker_task = asyncio.create_task(self._delivery_loop(), name="layerly-webhook-worker")
        logger.debug("WebhookDispatcher started → %s", self._cfg.webhook_url)
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.flush(timeout=10.0)
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        if self._http:
            await self._http.aclose()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def stats(self) -> DispatchStats:
        """Live delivery statistics."""
        return self._stats

    @property
    def queue_depth(self) -> int:
        """Number of events waiting to be delivered."""
        return self._queue.qsize()

    async def enqueue(
        self,
        payload: dict,
        *,
        kind: EventKind = EventKind.STATE,
        serial: str = "",
    ) -> bool:
        """
        Add an event to the delivery queue.

        Returns ``True`` if the event was accepted, ``False`` if it was
        discarded due to sampling or queue overflow.

        Parameters
        ----------
        payload : dict
            JSON-serialisable dict to POST to layerly.cloud.
        kind : EventKind
            Event classification; controls whether sampling applies.
        serial : str
            Printer serial — used for per-printer sample counting.
        """
        if not self._cfg.is_configured:
            return False

        # Apply sampling only to regular STATE events
        if kind == EventKind.STATE:
            count = self._sample_counter.get(serial, 0) + 1
            self._sample_counter[serial] = count
            if count % self._cfg.event_sample_rate != 0:
                return False

        event = _QueuedEvent(payload=payload, kind=kind)

        try:
            self._queue.put_nowait(event)
            self._stats.enqueued += 1
            return True
        except asyncio.QueueFull:
            self._stats.queue_overflow += 1
            logger.warning("Webhook queue full — dropping %s event for %s", kind.name, serial)
            return False

    async def flush(self, timeout: float = 30.0) -> None:
        """Wait until the queue is empty or timeout elapses."""
        try:
            await asyncio.wait_for(self._queue.join(), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning("flush() timed out with %d events remaining", self._queue.qsize())

    # ------------------------------------------------------------------
    # Background delivery loop
    # ------------------------------------------------------------------

    async def _delivery_loop(self) -> None:
        """Drain the queue indefinitely, delivering one event at a time."""
        while True:
            try:
                event = await self._queue.get()
                await self._deliver(event)
                self._queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("Unexpected dispatcher error: %s", exc, exc_info=True)

    async def _deliver(self, event: _QueuedEvent) -> None:
        """Attempt delivery; re-queue on failure up to max_retries."""
        delay = self._cfg.retry_base_delay

        for attempt in range(1, self._cfg.max_retries + 1):
            try:
                assert self._http
                resp = await self._http.post(
                    self._cfg.webhook_url,
                    json=event.payload,
                    headers={
                        "Authorization": f"Bearer {self._cfg.api_key}",
                        "Content-Type": "application/json",
                        "X-Layerly-Event": event.kind.name.lower(),
                        "X-Layerly-SDK": "layerly-bambu/1.0",
                    },
                )
                if resp.status_code in (200, 201, 202, 204):
                    self._stats.delivered += 1
                    logger.debug("Delivered %s event (HTTP %d)", event.kind.name, resp.status_code)
                    return

                # 4xx errors are not retried (permanent failures)
                if 400 <= resp.status_code < 500:
                    logger.warning(
                        "Layerly rejected %s event (HTTP %d) — dropping",
                        event.kind.name,
                        resp.status_code,
                    )
                    self._stats.dropped += 1
                    return

                logger.warning(
                    "Layerly returned HTTP %d for %s event (attempt %d/%d)",
                    resp.status_code,
                    event.kind.name,
                    attempt,
                    self._cfg.max_retries,
                )

            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
                logger.warning(
                    "Network error delivering %s event (attempt %d/%d): %s",
                    event.kind.name,
                    attempt,
                    self._cfg.max_retries,
                    exc,
                )

            if attempt < self._cfg.max_retries:
                self._stats.retried += 1
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60.0)

        self._stats.dropped += 1
        logger.error(
            "Dropped %s event after %d failed attempts",
            event.kind.name,
            self._cfg.max_retries,
        )
