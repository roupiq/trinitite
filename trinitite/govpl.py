"""Download an explicit allowlist of public web sources for offline use."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from trinitite.settings import download_limit_bytes

DEFAULT_TIMEOUT_SECONDS = 10
DOWNLOAD_READ_CHUNK_BYTES = 64 * 1024
USER_AGENT = "TrinititeOfflinePrototype/0.1 (local gov.pl cache)"


@dataclass(frozen=True)
class SyncResult:
    url: str
    status: str
    path: Path | None = None
    message: str | None = None
    error_code: str | None = None
    http_status: int | None = None


def load_sources(path: Path) -> list[str]:
    """Load one URL per line; blank lines and comments are ignored."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def validate_source_url(url: str) -> None:
    parts = urlsplit(url)
    hostname = (parts.hostname or "").lower()
    port = parts.port
    expected_port = 443 if parts.scheme.lower() == "https" else 80
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not hostname
        or parts.username is not None
        or parts.password is not None
        or port not in (None, expected_port)
    ):
        raise ValueError(
            f"Only public HTTP(S) source URLs on standard ports are allowed: {url}"
        )
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        if (
            "." not in hostname
            or hostname.endswith(
                (".localhost", ".local", ".internal", ".test", ".invalid", ".example")
            )
        ):
            raise ValueError(
                f"Only public HTTP(S) source URLs on standard ports are allowed: {url}"
            )
    else:
        if not address.is_global:
            raise ValueError(
                f"Only public HTTP(S) source URLs on standard ports are allowed: {url}"
            )


class _PublicSourceRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self, request, response, code, message, headers, new_url
    ):
        validate_source_url(new_url)
        return super().redirect_request(
            request, response, code, message, headers, new_url
        )


def _open_request(request: Request, *, timeout: int):
    return build_opener(_PublicSourceRedirectHandler()).open(
        request, timeout=timeout
    )


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(DOWNLOAD_READ_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_bounded_response(
    response,
    max_bytes: int,
    progress_callback: Callable[[int, float], None] | None,
) -> bytes | None:
    chunks = []
    total_bytes = 0
    started_at = time.monotonic()
    while total_bytes <= max_bytes:
        chunk = response.read(
            min(DOWNLOAD_READ_CHUNK_BYTES, max_bytes + 1 - total_bytes)
        )
        if not chunk:
            break
        total_bytes += len(chunk)
        if progress_callback is not None:
            progress_callback(total_bytes, time.monotonic() - started_at)
        if total_bytes > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


class GovPlDownloader:
    def __init__(
        self,
        destination: Path,
        *,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
        max_bytes: int | None = None,
    ) -> None:
        if max_bytes is not None and max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")
        self.destination = destination
        self.timeout = timeout
        self.max_bytes = max_bytes if max_bytes is not None else download_limit_bytes()

    @staticmethod
    def _title_from_content_disposition(value: str | None) -> str | None:
        if not value:
            return None
        header = Message()
        header["Content-Disposition"] = value
        filename = header.get_filename()
        if not filename:
            return None
        filename = Path(filename.replace("\\", "/")).name
        title = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
        if not title or re.fullmatch(r"[0-9a-f -]{16,}", title, re.IGNORECASE):
            return None
        return title

    def _paths_for(
        self, url: str, content_type: str = "", content: bytes = b""
    ) -> tuple[Path, Path]:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        url_suffix = Path(urlsplit(url).path).suffix.lower()
        if content.startswith(b"%PDF-") or "application/pdf" in content_type.lower():
            suffix = ".pdf"
        elif "text/html" in content_type.lower():
            suffix = ".html"
        elif url_suffix in {".pdf", ".html", ".htm"}:
            suffix = url_suffix
        else:
            suffix = ".bin"
        return self.destination / f"{digest}{suffix}", self.destination / f"{digest}.json"

    def sync_one(
        self,
        url: str,
        *,
        progress_callback: Callable[[int, float], None] | None = None,
    ) -> SyncResult:
        try:
            validate_source_url(url)
            content_path, metadata_path = self._paths_for(url)
            previous = {}
            if metadata_path.exists():
                previous = json.loads(metadata_path.read_text(encoding="utf-8"))
                cached_name = previous.get("filename")
                if cached_name:
                    if Path(cached_name).name != cached_name:
                        raise ValueError(f"Invalid cached filename in {metadata_path}")
                    content_path = self.destination / cached_name
                if not content_path.is_file():
                    previous = {}
                    content_path, _ = self._paths_for(url)
            cached_content_path = content_path

            headers = {"User-Agent": USER_AGENT}
            if previous.get("etag"):
                headers["If-None-Match"] = previous["etag"]
            if previous.get("last_modified"):
                headers["If-Modified-Since"] = previous["last_modified"]
            request = Request(url, headers=headers)

            try:
                with _open_request(request, timeout=self.timeout) as response:
                    content = _read_bounded_response(
                        response,
                        self.max_bytes,
                        progress_callback,
                    )
                    if content is None:
                        return SyncResult(
                            url,
                            "error",
                            message=f"Response exceeds {self.max_bytes} bytes",
                            error_code="too_large",
                        )
                    etag = response.headers.get("ETag")
                    last_modified = response.headers.get("Last-Modified")
                    content_type = response.headers.get("Content-Type", "")
                    display_title = self._title_from_content_disposition(
                        response.headers.get("Content-Disposition")
                    )
            except HTTPError as error:
                if error.code == 304 and content_path.is_file():
                    return SyncResult(url, "unchanged", content_path)
                if error.code == 304:
                    return SyncResult(
                        url,
                        "error",
                        message="Server returned 304 but no cache exists",
                        http_status=error.code,
                    )
                return SyncResult(
                    url,
                    "error",
                    message=f"HTTP {error.code}: {error.reason}",
                    http_status=error.code,
                )

            content_path, metadata_path = self._paths_for(url, content_type, content)
            content_hash = hashlib.sha256(content).hexdigest()
            checked_at = datetime.now(timezone.utc).isoformat()
            metadata = {
                "url": url,
                "filename": content_path.name,
                "downloaded_at": checked_at,
                "content_type": content_type,
                "etag": etag,
                "last_modified": last_modified,
                "sha256": content_hash,
            }
            if display_title:
                metadata["title"] = display_title
            elif isinstance(previous.get("title"), str):
                metadata["title"] = previous["title"]

            if (
                cached_content_path.is_file()
                and _sha256_file(cached_content_path) == content_hash
            ):
                if cached_content_path != content_path:
                    _atomic_write(content_path, content)
                metadata["downloaded_at"] = previous.get("downloaded_at", checked_at)
                _atomic_write(
                    metadata_path,
                    json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
                )
                if cached_content_path != content_path:
                    cached_content_path.unlink(missing_ok=True)
                return SyncResult(url, "unchanged", content_path)

            _atomic_write(content_path, content)
            _atomic_write(
                metadata_path,
                json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
            )
            previous_name = previous.get("filename")
            if previous_name and previous_name != content_path.name:
                previous_path = self.destination / previous_name
                if Path(previous_name).name == previous_name and previous_path.parent == self.destination:
                    previous_path.unlink(missing_ok=True)
            return SyncResult(url, "downloaded", content_path)
        except (OSError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
            return SyncResult(url, "error", message=str(error))

    def sync_all(self, sources: list[str]) -> list[SyncResult]:
        return [self.sync_one(url) for url in sources]
