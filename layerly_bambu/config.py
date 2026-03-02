"""
layerly_bambu.config
~~~~~~~~~~~~~~~~~~~~
Configuration dataclasses consumed by every component of the SDK.
All values have safe defaults so callers only need to override what they care about.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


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
class LayerlyBambuConfig:
    """
    Top-level configuration object.  Pass a single instance of this to the
    :class:`~layerly_bambu.LayerlyBambuClient` constructor.

    All sub-configs have reasonable defaults, so the minimum usage is simply::

        from layerly_bambu import LayerlyBambuConfig
        cfg = LayerlyBambuConfig()          # all defaults
        cfg.cloud.region = BambuRegion.CHINA  # override only what you need
    """

    cloud: CloudConfig = field(default_factory=CloudConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    ftp: FtpConfig = field(default_factory=FtpConfig)
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
