"""Tests for layerly_bambu.webhook"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from layerly_bambu.webhook import WebhookDispatcher, EventKind, DispatchStats
from layerly_bambu.config import LayerlyCloudConfig


def _cfg(**kwargs) -> LayerlyCloudConfig:
    defaults = dict(api_key="lyr_test_key", base_url="https://layerly.test", max_retries=2, retry_base_delay=0.01)
    defaults.update(kwargs)
    return LayerlyCloudConfig(**defaults)


class TestDispatchStats:
    def test_to_dict_contains_all_keys(self):
        s = DispatchStats(enqueued=5, delivered=3, retried=1, dropped=1, queue_overflow=0)
        d = s.to_dict()
        assert d == {"enqueued": 5, "delivered": 3, "retried": 1, "dropped": 1, "queue_overflow": 0}


class TestEventSampling:
    @pytest.mark.asyncio
    async def test_state_events_sampled(self):
        cfg = _cfg(event_sample_rate=3)
        dispatcher = WebhookDispatcher(cfg)

        accepted = 0
        for i in range(9):
            result = await dispatcher.enqueue({"n": i}, kind=EventKind.STATE, serial="S001")
            if result:
                accepted += 1

        # With sample_rate=3, events 3, 6, 9 accepted → 3 accepted out of 9
        assert accepted == 3

    @pytest.mark.asyncio
    async def test_alert_events_bypass_sampling(self):
        cfg = _cfg(event_sample_rate=100)
        dispatcher = WebhookDispatcher(cfg)

        result = await dispatcher.enqueue({"alert": True}, kind=EventKind.ALERT, serial="S001")
        assert result is True

    @pytest.mark.asyncio
    async def test_print_start_bypasses_sampling(self):
        cfg = _cfg(event_sample_rate=100)
        dispatcher = WebhookDispatcher(cfg)
        result = await dispatcher.enqueue({}, kind=EventKind.PRINT_START, serial="S001")
        assert result is True

    @pytest.mark.asyncio
    async def test_unconfigured_dispatcher_rejects_all(self):
        cfg = LayerlyCloudConfig()  # no api_key
        dispatcher = WebhookDispatcher(cfg)
        result = await dispatcher.enqueue({"x": 1}, kind=EventKind.STATE)
        assert result is False

    @pytest.mark.asyncio
    async def test_queue_overflow(self):
        cfg = _cfg(max_queue_size=2, event_sample_rate=1)
        dispatcher = WebhookDispatcher(cfg)
        # Don't start delivery loop so queue fills up
        await dispatcher.enqueue({"n": 1}, kind=EventKind.ALERT)
        await dispatcher.enqueue({"n": 2}, kind=EventKind.ALERT)
        result = await dispatcher.enqueue({"n": 3}, kind=EventKind.ALERT)
        assert result is False
        assert dispatcher.stats.queue_overflow == 1


class TestDelivery:
    @pytest.mark.asyncio
    async def test_successful_delivery(self):
        cfg = _cfg(max_retries=1, event_sample_rate=1)

        mock_response = MagicMock()
        mock_response.status_code = 202

        mock_http = AsyncMock()
        mock_http.post = AsyncMock(return_value=mock_response)
        mock_http.aclose = AsyncMock()

        async with WebhookDispatcher(cfg) as dispatcher:
            dispatcher._http = mock_http
            await dispatcher.enqueue({"event": "test"}, kind=EventKind.ALERT)
            await dispatcher.flush(timeout=2.0)

        assert dispatcher.stats.delivered == 1
        assert dispatcher.stats.dropped == 0

    @pytest.mark.asyncio
    async def test_delivery_dropped_on_4xx(self):
        cfg = _cfg(max_retries=3, event_sample_rate=1)

        mock_response = MagicMock()
        mock_response.status_code = 400

        mock_http = AsyncMock()
        mock_http.post = AsyncMock(return_value=mock_response)
        mock_http.aclose = AsyncMock()

        async with WebhookDispatcher(cfg) as dispatcher:
            dispatcher._http = mock_http
            await dispatcher.enqueue({"event": "test"}, kind=EventKind.ALERT)
            await dispatcher.flush(timeout=2.0)

        # 4xx = permanent failure, no retries
        assert dispatcher.stats.delivered == 0
        assert dispatcher.stats.dropped == 1
        assert dispatcher.stats.retried == 0

    @pytest.mark.asyncio
    async def test_delivery_retried_on_5xx(self):
        cfg = _cfg(max_retries=2, retry_base_delay=0.01, event_sample_rate=1)

        ok_response = MagicMock(status_code=200)
        fail_response = MagicMock(status_code=503)

        mock_http = AsyncMock()
        mock_http.post = AsyncMock(side_effect=[fail_response, ok_response])
        mock_http.aclose = AsyncMock()

        async with WebhookDispatcher(cfg) as dispatcher:
            dispatcher._http = mock_http
            await dispatcher.enqueue({"event": "test"}, kind=EventKind.ALERT)
            await dispatcher.flush(timeout=2.0)

        assert dispatcher.stats.delivered == 1
        assert dispatcher.stats.retried == 1

    @pytest.mark.asyncio
    async def test_headers_include_api_key(self):
        cfg = _cfg(api_key="lyr_secret_key", event_sample_rate=1)

        mock_response = MagicMock(status_code=200)
        captured_kwargs = {}

        async def capture_post(url, **kwargs):
            captured_kwargs.update(kwargs)
            return mock_response

        mock_http = AsyncMock()
        mock_http.post = capture_post
        mock_http.aclose = AsyncMock()

        async with WebhookDispatcher(cfg) as dispatcher:
            dispatcher._http = mock_http
            await dispatcher.enqueue({"x": 1}, kind=EventKind.ALERT)
            await dispatcher.flush(timeout=2.0)

        headers = captured_kwargs.get("headers", {})
        assert "Bearer lyr_secret_key" in headers.get("Authorization", "")

    @pytest.mark.asyncio
    async def test_event_kind_in_header(self):
        cfg = _cfg(event_sample_rate=1)
        mock_response = MagicMock(status_code=200)
        captured_kwargs = {}

        async def capture_post(url, **kwargs):
            captured_kwargs.update(kwargs)
            return mock_response

        mock_http = AsyncMock()
        mock_http.post = capture_post
        mock_http.aclose = AsyncMock()

        async with WebhookDispatcher(cfg) as dispatcher:
            dispatcher._http = mock_http
            await dispatcher.enqueue({}, kind=EventKind.PRINT_START)
            await dispatcher.flush(timeout=2.0)

        assert captured_kwargs["headers"]["X-Layerly-Event"] == "print_start"


class TestQueueDepth:
    @pytest.mark.asyncio
    async def test_queue_depth_zero_when_empty(self):
        dispatcher = WebhookDispatcher(_cfg())
        assert dispatcher.queue_depth == 0
