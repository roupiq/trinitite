"""Download a small, explicit allowlist of gov.pl resources for offline use."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 10
USER_AGENT = "TrinititeOfflinePrototype/0.1 (local gov.pl cache)"


@dataclass(frozen=True)
class SyncResult:
    url: str
    status: str
    path: Path | None = None
    message: str | None = None


def load_sources(path: Path) -> list[str]:
    """Load one URL per line; blank lines and comments are ignored."""
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _validate_govpl_url(url: str) -> None:
    parts = urlsplit(url)
    hostname = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or not (hostname == "gov.pl" or hostname.endswith(".gov.pl"))
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
    ):
        raise ValueError(f"Only HTTPS URLs on gov.pl are allowed: {url}")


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


class GovPlDownloader:
    def __init__(
        self,
        destination: Path,
        *,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> None:
        self.destination = destination
        self.timeout = timeout
        self.max_bytes = max_bytes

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

    def sync_one(self, url: str) -> SyncResult:
        try:
            _validate_govpl_url(url)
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

            headers = {"User-Agent": USER_AGENT}
            if previous.get("etag"):
                headers["If-None-Match"] = previous["etag"]
            if previous.get("last_modified"):
                headers["If-Modified-Since"] = previous["last_modified"]
            request = Request(url, headers=headers)

            try:
                with urlopen(request, timeout=self.timeout) as response:
                    content = response.read(self.max_bytes + 1)
                    if len(content) > self.max_bytes:
                        return SyncResult(
                            url, "error", message=f"Response exceeds {self.max_bytes} bytes"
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
                    return SyncResult(url, "error", message="Server returned 304 but no cache exists")
                return SyncResult(url, "error", message=f"HTTP {error.code}: {error.reason}")

            content_path, metadata_path = self._paths_for(url, content_type, content)
            _atomic_write(content_path, content)
            metadata = {
                "url": url,
                "filename": content_path.name,
                "downloaded_at": datetime.now(timezone.utc).isoformat(),
                "content_type": content_type,
                "etag": etag,
                "last_modified": last_modified,
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            if display_title:
                metadata["title"] = display_title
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
