"""
layerly_bambu.transfer
~~~~~~~~~~~~~~~~~~~~~~
Async file transfer to Bambu Lab printers via FTPS (implicit TLS on port 990).

Key implementation notes
------------------------
* Printers use **implicit TLS** (FTPS, not SFTP) on port 990.
* The FTP username is always ``bblp``; the password is the printer's LAN
  access code.
* X1 / P1 series printers require SSL session reuse on the data channel
  (standard behaviour with OpenSSL).
* A1 / A1 Mini printers do **not** support SSL on the data channel — the
  control channel must use TLS but data transfers must fall back to a clear
  channel (``PROT C`` mode) to avoid connection resets.
* All transfers are passive-mode only (``PASV``).

Usage::

    from layerly_bambu.transfer import FileTransfer
    from layerly_bambu.config import FtpConfig

    cfg = FtpConfig(max_retries=3)
    t = FileTransfer("192.168.1.50", "12345678", config=cfg)
    remote_path = await t.upload(Path("/tmp/mymodel.3mf"), "/cache/")
"""

from __future__ import annotations

import asyncio
import ftplib
import io
import logging
import socket
import ssl
import time
from pathlib import Path
from typing import Callable

from .config import FtpConfig
from .exceptions import TransferError

logger = logging.getLogger(__name__)

# Printer models that require the data channel to stay unencrypted.
# Matched against the model string (upper-cased) from discovery or config.
_CLEAR_DATA_MODELS = frozenset({"N1", "N2S", "A1", "A1MINI", "A1-MINI", "A1 MINI"})

# FTP chunk size for uploads (1 MiB)
_CHUNK_BYTES = 1_048_576


# ---------------------------------------------------------------------------
# Internal FTPS client
# ---------------------------------------------------------------------------


class _BambuFtps(ftplib.FTP_TLS):
    """
    Subclass of :class:`ftplib.FTP_TLS` that optionally skips SSL session
    reuse on the data channel (required for A1 / A1 Mini printers).
    """

    def __init__(self, *, clear_data_channel: bool = False, **kwargs):
        self._clear_data = clear_data_channel
        super().__init__(**kwargs)

    def ntransfercmd(self, cmd: str, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._clear_data:
            # Leave the data connection unencrypted — A1 models require this.
            return conn, size
        # Wrap data connection in TLS (normal X1/P1 behaviour).
        conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


# ---------------------------------------------------------------------------
# FileTransfer
# ---------------------------------------------------------------------------


class FileTransfer:
    """
    Manages file uploads to a single Bambu Lab printer's FTPS server.

    Parameters
    ----------
    ip : str
        Printer's local IP address.
    access_code : str
        LAN access code (shown in the printer's network settings).
    config : FtpConfig | None
        FTP configuration; safe defaults are used when ``None``.
    printer_model : str | None
        Model identifier used to decide whether to use a clear data channel.
        Set this to the ``model`` field from :class:`~layerly_bambu.discovery.FoundPrinter`.
    on_progress : Callable[[int, int], None] | None
        Optional callback(bytes_sent, total_bytes) called after each chunk.
    """

    _USER = "bblp"

    def __init__(
        self,
        ip: str,
        access_code: str,
        *,
        config: FtpConfig | None = None,
        printer_model: str | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ):
        self._ip = ip
        self._access_code = access_code
        self._cfg = config or FtpConfig()
        self._model = (printer_model or "").strip().upper()
        self._on_progress = on_progress

    @property
    def _needs_clear_data(self) -> bool:
        return self._model in _CLEAR_DATA_MODELS

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def upload(self, local_path: Path, remote_directory: str | None = None) -> str:
        """
        Upload a local file to the printer.

        Parameters
        ----------
        local_path : Path
            Path to the file on disk.
        remote_directory : str | None
            Destination directory on the printer (default: ``FtpConfig.upload_path``).

        Returns
        -------
        str
            Full remote path of the uploaded file.

        Raises
        ------
        TransferError
            If all retry attempts fail.
        """
        if not local_path.exists():
            raise TransferError(f"Local file not found: {local_path}")

        dest_dir = (remote_directory or self._cfg.upload_path).rstrip("/") + "/"
        remote_path = dest_dir + local_path.name
        total_size = local_path.stat().st_size

        loop = asyncio.get_running_loop()
        delay = self._cfg.retry_delay

        for attempt in range(1, self._cfg.max_retries + 1):
            try:
                await loop.run_in_executor(
                    None,
                    self._do_upload,
                    local_path,
                    remote_path,
                    total_size,
                )
                logger.info("Uploaded %s → %s:%s", local_path.name, self._ip, remote_path)
                return remote_path

            except (ftplib.Error, OSError, ssl.SSLError) as exc:
                if attempt < self._cfg.max_retries:
                    logger.warning(
                        "Upload attempt %d/%d failed (%s); retrying in %.1fs",
                        attempt,
                        self._cfg.max_retries,
                        exc,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    delay *= 2
                else:
                    raise TransferError(
                        f"Upload of {local_path.name} to {self._ip} failed after "
                        f"{self._cfg.max_retries} attempts: {exc}"
                    ) from exc

        raise TransferError("Unreachable")  # pragma: no cover

    async def list_files(self, directory: str | None = None) -> list[str]:
        """
        Return the names of files in *directory* on the printer.

        Parameters
        ----------
        directory : str | None
            Remote directory to list (default: ``FtpConfig.upload_path``).
        """
        target = directory or self._cfg.upload_path
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._do_list, target)

    async def delete_file(self, remote_path: str) -> None:
        """Delete a file from the printer's storage."""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._do_delete, remote_path)

    # ------------------------------------------------------------------
    # Synchronous helpers (run in executor)
    # ------------------------------------------------------------------

    def _build_tls_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _connect(self) -> _BambuFtps:
        ctx = self._build_tls_context()
        ftp = _BambuFtps(
            clear_data_channel=self._needs_clear_data,
            context=ctx,
            timeout=int(self._cfg.timeout),
        )
        ftp.connect(self._ip, self._cfg.port)
        ftp.login(self._USER, self._access_code)
        if not self._needs_clear_data:
            ftp.prot_p()  # Protect data channel with TLS
        ftp.set_pasv(True)
        return ftp

    def _do_upload(self, local_path: Path, remote_path: str, total_bytes: int) -> None:
        ftp = self._connect()
        try:
            sent = 0
            with open(local_path, "rb") as fh:
                def chunked_store() -> None:
                    nonlocal sent
                    while True:
                        chunk = fh.read(_CHUNK_BYTES)
                        if not chunk:
                            break
                        yield chunk
                        sent += len(chunk)
                        if self._on_progress:
                            self._on_progress(sent, total_bytes)

                ftp.storbinary(f"STOR {remote_path}", _ChunkIterator(chunked_store()))
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    def _do_list(self, directory: str) -> list[str]:
        ftp = self._connect()
        try:
            return ftp.nlst(directory)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    def _do_delete(self, remote_path: str) -> None:
        ftp = self._connect()
        try:
            ftp.delete(remote_path)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Helper: iterator-backed IO adapter for storbinary
# ---------------------------------------------------------------------------


class _ChunkIterator(io.RawIOBase):
    """
    Adapts a chunk-generator to the ``io.RawIOBase`` interface so that
    ``ftplib.FTP.storbinary`` can consume it with its internal buffer.
    """

    def __init__(self, gen):
        self._gen = gen
        self._buf = b""

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray) -> int | None:
        while not self._buf:
            try:
                self._buf = next(self._gen)
            except StopIteration:
                return 0
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n
