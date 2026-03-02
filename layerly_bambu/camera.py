"""
layerly_bambu.camera
~~~~~~~~~~~~~~~~~~~~
Camera stream helpers for Bambu Lab printers.

Bambu Lab printers expose a live camera stream over RTSPS (RTSP over TLS).
The stream is protected with the same credentials used for MQTT/FTP.

Some models (X1C, X1E, P1S) also serve an HTTP MJPEG endpoint on port 10000
which is useful for single-frame snapshots without setting up a full RTSP
pipeline.

Usage::

    from layerly_bambu.camera import CameraStream

    stream = CameraStream(ip="192.168.1.50", access_code="12345678", serial="01S00C000000000")
    rtsp_url = stream.rtsps_url()                # rtsps://bblp:CODE@IP:322/streaming/live/1
    mjpeg_url = stream.mjpeg_snapshot_url()      # http://IP:10000/?action=snapshot
    stream_info = stream.to_dict()               # complete dict for layerly.cloud
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


# Printer models that support the MJPEG endpoint.
# A1 / A1 Mini do NOT have the HTTP endpoint — RTSPS only.
_MJPEG_CAPABLE_MODELS = frozenset({
    "X1", "X1C", "X1E",
    "P1P", "P1S",
    "BL-P001", "BL-P002",   # OEM codes for X1C / X1E
})

# RTSPS stream parameters
_RTSPS_PORT = 322
_RTSPS_PATH = "/streaming/live/1"

# MJPEG parameters
_MJPEG_PORT = 10000


@dataclass
class CameraStream:
    """
    Encapsulates the camera access details for a single printer.

    Parameters
    ----------
    ip : str
        Local IP address of the printer.
    access_code : str
        LAN access code used as the RTSP password.
    serial : str
        Printer serial (embedded in stream metadata).
    model : str | None
        Model string from discovery (used to decide MJPEG availability).
    username : str
        RTSP username (always ``"bblp"`` for Bambu Lab).
    """

    ip: str
    access_code: str
    serial: str = ""
    model: str | None = None
    username: str = "bblp"

    # ------------------------------------------------------------------
    # URL builders
    # ------------------------------------------------------------------

    def rtsps_url(self) -> str:
        """
        Return the RTSPS stream URL for use with ffmpeg, VLC, or similar.

        The URL follows the pattern::

            rtsps://bblp:<access_code>@<ip>:322/streaming/live/1

        Note: the certificate presented by the printer is self-signed.
        Pass ``-rtsp_transport tcp`` and disable certificate verification
        when using ffmpeg.
        """
        return (
            f"rtsps://{self.username}:{self.access_code}"
            f"@{self.ip}:{_RTSPS_PORT}{_RTSPS_PATH}"
        )

    def rtsps_url_masked(self) -> str:
        """Return the RTSPS URL with the access code replaced by ``****`` for logging."""
        return (
            f"rtsps://{self.username}:****"
            f"@{self.ip}:{_RTSPS_PORT}{_RTSPS_PATH}"
        )

    def mjpeg_snapshot_url(self) -> str | None:
        """
        Return the HTTP snapshot URL for models that support it, or ``None``.

        The endpoint returns a JPEG image and is available on X1 / P1 series
        printers.  A1 / A1 Mini models do not have this endpoint.
        """
        if not self._has_mjpeg:
            return None
        return f"http://{self.ip}:{_MJPEG_PORT}/?action=snapshot"

    def mjpeg_stream_url(self) -> str | None:
        """
        Return the continuous MJPEG stream URL (motion JPEG).

        Returns ``None`` for models that do not support the HTTP endpoint.
        """
        if not self._has_mjpeg:
            return None
        return f"http://{self.ip}:{_MJPEG_PORT}/?action=stream"

    # ------------------------------------------------------------------
    # ffmpeg helpers
    # ------------------------------------------------------------------

    def ffmpeg_snapshot_args(self) -> list[str]:
        """
        Return an ``ffmpeg`` argument list that captures a single JPEG frame
        from the RTSPS stream.

        Example usage::

            import subprocess
            args = ["ffmpeg"] + stream.ffmpeg_snapshot_args() + ["-y", "snapshot.jpg"]
            subprocess.run(args, check=True)
        """
        return [
            "-rtsp_transport", "tcp",
            "-timeout", "5000000",   # 5 s in microseconds
            "-tls_verify", "0",
            "-i", self.rtsps_url(),
            "-vframes", "1",
            "-f", "image2",
        ]

    def ffmpeg_record_args(self, output_path: str, *, duration_seconds: int = 0) -> list[str]:
        """
        Return an ``ffmpeg`` argument list for recording the stream to a file.

        Parameters
        ----------
        output_path : str
            Destination file path (e.g. ``"timelapse.mp4"``).
        duration_seconds : int
            Record for this many seconds, then stop.  ``0`` = record until
            ffmpeg is interrupted.
        """
        args = [
            "-rtsp_transport", "tcp",
            "-tls_verify", "0",
            "-i", self.rtsps_url(),
            "-c", "copy",
        ]
        if duration_seconds > 0:
            args += ["-t", str(duration_seconds)]
        args.append(output_path)
        return args

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        """
        Return a dict ready to embed in layerly.cloud API responses.

        The access code is **not** included — it must never be returned to
        untrusted clients.
        """
        return {
            "serial": self.serial,
            "model": self.model,
            "ip": self.ip,
            "rtsps_port": _RTSPS_PORT,
            "rtsps_path": _RTSPS_PATH,
            "rtsps_url_template": f"rtsps://bblp:<access_code>@{self.ip}:{_RTSPS_PORT}{_RTSPS_PATH}",
            "mjpeg_snapshot_url": self.mjpeg_snapshot_url(),
            "mjpeg_stream_url": self.mjpeg_stream_url(),
            "has_mjpeg": self._has_mjpeg,
        }

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    @property
    def _has_mjpeg(self) -> bool:
        if not self.model:
            return False
        return self.model.upper().replace(" ", "") in {
            m.upper().replace(" ", "") for m in _MJPEG_CAPABLE_MODELS
        }
