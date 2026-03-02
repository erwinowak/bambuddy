"""
layerly_bambu.discovery
~~~~~~~~~~~~~~~~~~~~~~~
Local-network discovery of Bambu Lab printers via SSDP multicast.

Bambu printers periodically broadcast SSDP NOTIFY messages on UDP port 2021
(not the UPnP-standard 1900).  This module listens for those messages and
also supports active M-SEARCH probing.

Usage::

    from layerly_bambu.discovery import Scanner
    from layerly_bambu.config import DiscoveryConfig

    cfg = DiscoveryConfig(scan_timeout=8.0)
    scanner = Scanner(cfg)
    found = await scanner.scan()
    for p in found:
        print(p.serial, p.ip)
"""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import struct
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import DiscoveryConfig
from .exceptions import DiscoveryError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class FoundPrinter:
    """
    A Bambu Lab printer discovered on the local network.

    Attributes
    ----------
    serial : str
        Printer serial number parsed from the SSDP USN header.
    ip : str
        Source IP address of the SSDP advertisement.
    name : str
        Friendly name from the ``DevName.bambu.com`` header.
    model : str | None
        Model code from the ``DevModel.bambu.com`` header, e.g. ``"BL-P001"``.
    discovered_at : str
        ISO-8601 UTC timestamp.
    """

    serial: str
    ip: str
    name: str
    model: str | None = None
    discovered_at: str = ""

    def __post_init__(self) -> None:
        if not self.discovered_at:
            self.discovered_at = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "serial": self.serial,
            "ip": self.ip,
            "name": self.name,
            "model": self.model,
            "discovered_at": self.discovered_at,
        }


# ---------------------------------------------------------------------------
# SSDP helpers
# ---------------------------------------------------------------------------

_MSEARCH_TEMPLATE = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: {addr}:{port}\r\n"
    'MAN: "ssdp:discover"\r\n'
    "MX: 3\r\n"
    "ST: {st}\r\n"
    "\r\n"
)

_HEADER_RE = re.compile(r"^([\w\-\.]+):\s*(.+)$", re.IGNORECASE | re.MULTILINE)
# Bambu serials appear as the last token after the final '::' in the USN.
# Format: uuid:<id>::urn:bambulab-com:device:3dprinter:1::<SERIAL>
_SERIAL_RE = re.compile(r"::([A-Z0-9]{15,})\s*$", re.IGNORECASE | re.MULTILINE)


def _parse_headers(raw: str) -> dict[str, str]:
    return {m.group(1).lower(): m.group(2).strip() for m in _HEADER_RE.finditer(raw)}


def _extract_serial(usn: str) -> str | None:
    m = _SERIAL_RE.search(usn)
    return m.group(1) if m else None


def _build_msearch(cfg: DiscoveryConfig) -> bytes:
    msg = _MSEARCH_TEMPLATE.format(
        addr=cfg.multicast_group,
        port=cfg.port,
        st=cfg.search_target,
    )
    return msg.encode()


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------


class Scanner:
    """
    Discovers Bambu Lab printers on the local network using SSDP.

    The scanner:
      1. Binds a UDP socket to the SSDP port.
      2. Joins the SSDP multicast group to receive unsolicited NOTIFY messages.
      3. Sends an M-SEARCH probe to request immediate replies.
      4. Collects replies until the configured timeout elapses.
      5. Returns deduplicated :class:`FoundPrinter` objects.
    """

    def __init__(self, config: DiscoveryConfig | None = None):
        self._cfg = config or DiscoveryConfig()

    async def scan(self) -> list[FoundPrinter]:
        """
        Run a one-shot scan and return all printers found within the timeout.

        Raises
        ------
        DiscoveryError
            If the UDP socket cannot be created (e.g., due to OS permissions).
        """
        found: dict[str, FoundPrinter] = {}
        loop = asyncio.get_running_loop()

        sock = self._open_socket()
        try:
            msearch = _build_msearch(self._cfg)
            sock.sendto(msearch, (self._cfg.multicast_group, self._cfg.port))

            deadline = loop.time() + self._cfg.scan_timeout
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    data, addr = await asyncio.wait_for(
                        loop.run_in_executor(None, lambda: sock.recvfrom(4096)),
                        timeout=remaining,
                    )
                except asyncio.TimeoutError:
                    break

                ip = addr[0]
                try:
                    text = data.decode("utf-8", errors="replace")
                    printer = self._parse_ssdp(text, ip)
                    if printer and printer.serial not in found:
                        found[printer.serial] = printer
                        logger.debug("Discovered: %s @ %s (%s)", printer.serial, ip, printer.model)
                except Exception as exc:
                    logger.debug("Parse error from %s: %s", ip, exc)

        finally:
            sock.close()

        return list(found.values())

    # ------------------------------------------------------------------
    # Socket helpers
    # ------------------------------------------------------------------

    def _open_socket(self) -> socket.socket:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except (AttributeError, OSError):
                pass
            sock.setblocking(False)
            sock.bind(("", self._cfg.port))

            # Join multicast group on all interfaces
            mreq = struct.pack("4sL", socket.inet_aton(self._cfg.multicast_group), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

            return sock
        except OSError as exc:
            raise DiscoveryError(f"Cannot open SSDP socket on port {self._cfg.port}: {exc}") from exc

    # ------------------------------------------------------------------
    # SSDP parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_ssdp(text: str, source_ip: str) -> FoundPrinter | None:
        """
        Parse an SSDP NOTIFY or HTTP/1.1 200 OK message into a FoundPrinter.
        Returns ``None`` if the message is not from a Bambu Lab printer.
        """
        if "bambulab" not in text.lower():
            return None

        headers = _parse_headers(text)
        usn = headers.get("usn", "")
        serial = _extract_serial(usn)
        if not serial:
            return None

        return FoundPrinter(
            serial=serial,
            ip=source_ip,
            name=headers.get("devname.bambu.com", headers.get("server", "Bambu Printer")),
            model=headers.get("devmodel.bambu.com") or headers.get("devmodelname.bambu.com"),
        )
