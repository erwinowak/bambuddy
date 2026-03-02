"""Tests for layerly_bambu.config"""

import pytest
from layerly_bambu.config import (
    BambuRegion,
    CloudConfig,
    DiscoveryConfig,
    FtpConfig,
    HeartbeatConfig,
    LayerlyBambuConfig,
    LayerlyCloudConfig,
    MqttConfig,
)


class TestCloudConfig:
    def test_global_base_url(self):
        cfg = CloudConfig(region=BambuRegion.GLOBAL)
        assert cfg.base_url == "https://api.bambulab.com"

    def test_china_base_url(self):
        cfg = CloudConfig(region=BambuRegion.CHINA)
        assert cfg.base_url == "https://api.bambulab.cn"

    def test_defaults(self):
        cfg = CloudConfig()
        assert cfg.http_timeout == 30.0
        assert cfg.token_lifetime_days == 30


class TestLayerlyCloudConfig:
    def test_webhook_url_composition(self):
        cfg = LayerlyCloudConfig(base_url="https://layerly.cloud", webhook_path="/api/bambu/ingest")
        assert cfg.webhook_url == "https://layerly.cloud/api/bambu/ingest"

    def test_trailing_slash_stripped(self):
        cfg = LayerlyCloudConfig(base_url="https://layerly.cloud/", webhook_path="/api/bambu/ingest")
        assert cfg.webhook_url == "https://layerly.cloud/api/bambu/ingest"

    def test_is_configured_false_when_no_api_key(self):
        assert not LayerlyCloudConfig().is_configured

    def test_is_configured_true_when_api_key_set(self):
        assert LayerlyCloudConfig(api_key="lyr_abc123").is_configured

    def test_defaults(self):
        cfg = LayerlyCloudConfig()
        assert cfg.event_sample_rate == 3
        assert cfg.max_retries == 5
        assert cfg.stream_alerts is True
        assert cfg.stream_print_lifecycle is True


class TestHeartbeatConfig:
    def test_defaults(self):
        cfg = HeartbeatConfig()
        assert cfg.interval == 45.0
        assert cfg.stale_after == 120.0
        assert cfg.enabled is True

    def test_can_disable(self):
        cfg = HeartbeatConfig(enabled=False)
        assert not cfg.enabled


class TestLayerlyBambuConfig:
    def test_all_sub_configs_present(self):
        cfg = LayerlyBambuConfig()
        assert isinstance(cfg.cloud, CloudConfig)
        assert isinstance(cfg.mqtt, MqttConfig)
        assert isinstance(cfg.ftp, FtpConfig)
        assert isinstance(cfg.discovery, DiscoveryConfig)
        assert isinstance(cfg.heartbeat, HeartbeatConfig)
        assert isinstance(cfg.layerly, LayerlyCloudConfig)

    def test_independent_instances(self):
        a = LayerlyBambuConfig()
        b = LayerlyBambuConfig()
        a.layerly.api_key = "lyr_a"
        b.layerly.api_key = "lyr_b"
        assert a.layerly.api_key != b.layerly.api_key
