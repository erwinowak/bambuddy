"""
layerly_bambu.config
~~~~~~~~~~~~~~~~~~~~
Configuration dataclasses consumed by every component of the SDK.
All values have safe defaults so callers only need to override what they care about.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


class BambuRegion(str, Enum):
    """Bambu Lab data-center region."""

    GLOBAL = "global"
    CHINA = "china"


@dataclass
class CloudConfig:
    """
    Connection parameters for the Bambu Lab Cloud REST API.

    Parameters
    ----------
    region : BambuRegion
        Which Bambu Lab data-center to use.
    http_timeout : float
        Seconds before an HTTP request times out.
    token_lifetime_days : int
        How long (in days) the SDK considers a cached access-token valid before
        it proactively requests a refresh.
    """

    region: BambuRegion = BambuRegion.GLOBAL
    http_timeout: float = 30.0
    token_lifetime_days: int = 30

    @property
    def base_url(self) -> str:
        return (
            "https://api.bambulab.com"
            if self.region == BambuRegion.GLOBAL
            else "https://api.bambulab.cn"
        )


@dataclass
class MqttConfig:
    """
    Connection parameters for the encrypted MQTT broker running on each printer.

    Parameters
    ----------
    port : int
        TLS port the printer listens on (always 8883 in practice).
    keepalive : int
        MQTT keepalive interval in seconds.
    reconnect_delay : float
        Seconds to wait before attempting a reconnect after a drop.
    max_reconnect_attempts : int
        Maximum number of automatic reconnect attempts (0 = unlimited).
    command_qos : int
        MQTT QoS level used for *outgoing* command messages.
        Must be 1 — printers silently ignore QoS-0 messages when busy.
    log_messages : bool
        When ``True`` every inbound and outbound MQTT payload is kept in an
        in-memory circular buffer that callers can inspect for debugging.
    log_buffer_size : int
        Maximum number of messages held in the debug buffer.
    """

    port: int = 8883
    keepalive: int = 60
    reconnect_delay: float = 5.0
    max_reconnect_attempts: int = 0
    command_qos: int = 1
    log_messages: bool = False
    log_buffer_size: int = 200


@dataclass
class FtpConfig:
    """
    Parameters for uploading print files to the printer's built-in FTP server.

    Parameters
    ----------
    port : int
        FTP port on the printer (always 990 — FTPS implicit TLS).
    timeout : float
        Per-operation timeout in seconds.
    max_retries : int
        How many times to retry a failed upload before raising ``TransferError``.
    retry_delay : float
        Base delay between retries in seconds (doubled on each attempt).
    upload_path : str
        Remote path where files are deposited on the printer's SD card.
    """

    port: int = 990
    timeout: float = 30.0
    max_retries: int = 3
    retry_delay: float = 2.0
    upload_path: str = "/cache/"


@dataclass
class DiscoveryConfig:
    """
    Parameters for local-network printer discovery via SSDP multicast.

    Parameters
    ----------
    multicast_group : str
        SSDP multicast address — same as the UPnP standard address.
    port : int
        Port Bambu printers broadcast on (non-standard: 2021, not 1900).
    search_target : str
        SSDP search-target that identifies Bambu printers.
    scan_timeout : float
        Seconds to listen for SSDP replies before the scan finishes.
    """

    multicast_group: str = "239.255.255.250"
    port: int = 2021
    search_target: str = "urn:bambulab-com:device:3dprinter:1"
    scan_timeout: float = 10.0


@dataclass
class HeartbeatConfig:
    """
    Active health-check parameters for MQTT connections.

    Parameters
    ----------
    interval : float
        Seconds between outgoing ``pushall`` probes.
    stale_after : float
        Seconds of silence from the printer after which the connection is
        considered stale and a forced reconnect is triggered.
        Must be greater than ``interval``.
    enabled : bool
        Set to ``False`` to disable heartbeats entirely (not recommended in
        production — useful during integration testing).
    """

    interval: float = 45.0
    stale_after: float = 120.0
    enabled: bool = True


@dataclass
class LayerlyCloudConfig:
    """
    Configuration for the layerly.cloud backend.

    Parameters
    ----------
    base_url : str
        Root URL of the layerly.cloud API (no trailing slash).
    api_key : str
        Service-to-service API key issued by layerly.cloud.
    webhook_path : str
        Path under ``base_url`` that receives Bambu printer events via HTTP POST.
    http_timeout : float
        Seconds before an outbound HTTP POST times out.
    max_queue_size : int
        Maximum number of events held in memory when layerly.cloud is unreachable.
        Oldest events are discarded when the queue is full.
    max_retries : int
        Per-event delivery attempts before the event is dropped.
    retry_base_delay : float
        Base delay (seconds) before a failed delivery is retried; doubled each attempt.
    event_sample_rate : int
        Post every N-th state-change event to reduce traffic on fast-updating printers.
        Set to 1 to post every event.
    stream_alerts : bool
        When ``True``, HMS alert events bypass sampling and are always delivered.
    stream_print_lifecycle : bool
        When ``True``, print-start / print-end events bypass sampling.
    """

    base_url: str = "https://layerly.cloud"
    api_key: str = ""
    webhook_path: str = "/api/integrations/bambu/ingest"
    http_timeout: float = 10.0
    max_queue_size: int = 500
    max_retries: int = 5
    retry_base_delay: float = 2.0
    event_sample_rate: int = 3
    stream_alerts: bool = True
    stream_print_lifecycle: bool = True

    @property
    def webhook_url(self) -> str:
        return self.base_url.rstrip("/") + self.webhook_path

    @property
    def is_configured(self) -> bool:
        """``True`` when an API key has been set."""
        return bool(self.api_key)


@dataclass
class LayerlyBambuConfig:
    """
    Top-level configuration object.

    All sub-configs have reasonable defaults, so the minimum viable setup is::

        from layerly_bambu import LayerlyBambuConfig, LayerlyCloudConfig

        cfg = LayerlyBambuConfig()
        cfg.layerly.api_key = "lyr_..."          # your layerly.cloud key
        cfg.layerly.base_url = "https://layerly.cloud"
        cfg.cloud.region = BambuRegion.CHINA     # if needed
    """

    cloud: CloudConfig = field(default_factory=CloudConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    ftp: FtpConfig = field(default_factory=FtpConfig)
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    heartbeat: HeartbeatConfig = field(default_factory=HeartbeatConfig)
    layerly: LayerlyCloudConfig = field(default_factory=LayerlyCloudConfig)
