import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request
from unittest.mock import patch

from trinitite.govpl import (
    DOWNLOAD_READ_CHUNK_BYTES,
    GovPlDownloader,
    _PublicSourceRedirectHandler,
)


class FakeResponse:
    def __init__(
        self,
        content: bytes,
        content_type: str = "text/html; charset=utf-8",
        content_disposition: str | None = None,
    ) -> None:
        self.content = content
        self.offset = 0
        self.headers = {
            "ETag": '"v1"',
            "Last-Modified": "Sat, 05 Dec 2026 12:00:00 GMT",
            "Content-Type": content_type,
        }
        if content_disposition:
            self.headers["Content-Disposition"] = content_disposition

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self.content) - self.offset
        chunk = self.content[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class GovPlDownloaderTests(unittest.TestCase):
    def test_downloads_source_and_persists_validator_metadata(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"<p>RCB</p>"),
            ):
                result = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(result.status, "downloaded")
            self.assertEqual(result.path.read_bytes(), b"<p>RCB</p>")
            metadata = (result.path.parent / f"{result.path.stem}.json").read_text()
            self.assertIn('"etag": "\\"v1\\""', metadata)

    def test_304_keeps_existing_cached_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"cached"),
            ):
                first = downloader.sync_one("https://www.gov.pl/web/rcb")
            with patch(
                "trinitite.govpl._open_request",
                side_effect=HTTPError(
                    "https://www.gov.pl/web/rcb", 304, "Not Modified", {}, None
                ),
            ):
                second = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(second.status, "unchanged")
            self.assertEqual(second.path, first.path)
            self.assertEqual(second.path.read_bytes(), b"cached")

    def test_identical_200_response_is_reported_as_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"<p>RCB</p>"),
            ):
                first = downloader.sync_one("https://www.gov.pl/web/rcb")
            first_metadata = json.loads(first.path.with_suffix(".json").read_text())

            updated_response = FakeResponse(b"<p>RCB</p>")
            updated_response.headers["ETag"] = '"v2"'
            with patch(
                "trinitite.govpl._open_request",
                return_value=updated_response,
            ):
                second = downloader.sync_one("https://www.gov.pl/web/rcb")
            second_metadata = json.loads(second.path.with_suffix(".json").read_text())

        self.assertEqual(first.status, "downloaded")
        self.assertEqual(second.status, "unchanged")
        self.assertEqual(second.path, first.path)
        self.assertEqual(second_metadata["etag"], '"v2"')
        self.assertEqual(
            second_metadata["downloaded_at"],
            first_metadata["downloaded_at"],
        )

    def test_downloads_external_https_source(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"<p>iFixit</p>"),
            ):
                result = downloader.sync_one("https://www.ifixit.com/")

            self.assertEqual(result.status, "downloaded")
            self.assertEqual(result.path.read_bytes(), b"<p>iFixit</p>")

    def test_downloads_configured_http_source(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"<p>Public source</p>"),
            ):
                result = downloader.sync_one("http://public.example.org/resource")

        self.assertEqual(result.status, "downloaded")

    def test_rejects_local_or_unsupported_urls_without_network_access(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            for url in (
                "file:///etc/passwd",
                "http://127.0.0.1/data",
                "https://[::1]/data",
                "https://www.ifixit.com:444/",
            ):
                with patch("trinitite.govpl._open_request") as mock_open:
                    result = downloader.sync_one(url)

                self.assertEqual(result.status, "error")
                mock_open.assert_not_called()

    def test_rejects_redirects_to_local_addresses(self):
        handler = _PublicSourceRedirectHandler()

        with self.assertRaises(ValueError):
            handler.redirect_request(
                Request("https://www.ifixit.com/"),
                None,
                302,
                "Found",
                {},
                "http://127.0.0.1/private",
            )

    def test_reports_oversized_download_without_replacing_cache(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory), max_bytes=3)
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(b"large"),
            ):
                result = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(result.status, "error")
            self.assertIn("exceeds", result.message)
            self.assertEqual(result.error_code, "too_large")
            self.assertEqual(list(Path(temporary_directory).glob("*.html")), [])

    def test_download_limit_comes_from_environment_setting(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch.dict("os.environ", {"TRINITITE_MAX_DOWNLOAD_MB": "2"}):
                downloader = GovPlDownloader(Path(temporary_directory))

            self.assertEqual(downloader.max_bytes, 2_000_000)

    def test_download_progress_callback_reports_incremental_bytes(self):
        content = b"x" * (DOWNLOAD_READ_CHUNK_BYTES + 10)
        progress = []
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(
                Path(temporary_directory),
                max_bytes=len(content),
            )
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(content),
            ):
                result = downloader.sync_one(
                    "https://www.gov.pl/web/rcb",
                    progress_callback=lambda size, elapsed: progress.append(
                        (size, elapsed)
                    ),
                )
            downloaded_content = result.path.read_bytes()

        self.assertEqual(result.status, "downloaded", result.message)
        self.assertEqual(downloaded_content, content)
        self.assertGreaterEqual(len(progress), 2)
        self.assertEqual(progress[-1][0], len(content))
        self.assertGreaterEqual(progress[-1][1], 0)

    def test_rejects_invalid_download_limit_setting(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with (
                patch.dict("os.environ", {"TRINITITE_MAX_DOWNLOAD_MB": "0"}),
                self.assertRaisesRegex(ValueError, "TRINITITE_MAX_DOWNLOAD_MB"),
            ):
                GovPlDownloader(Path(temporary_directory))

    def test_detects_extensionless_govpl_pdf_attachment(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            pdf = b"%PDF-1.7\nexample"
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(pdf, "application/pdf"),
            ):
                result = downloader.sync_one(
                    "https://www.gov.pl/attachment/example-id"
                )

            self.assertEqual(result.status, "downloaded")
            self.assertEqual(result.path.suffix, ".pdf")
            self.assertEqual(result.path.read_bytes(), pdf)

    def test_persists_human_readable_attachment_title(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            pdf = b"%PDF-1.7\nexample"
            with patch(
                "trinitite.govpl._open_request",
                return_value=FakeResponse(
                    pdf,
                    "application/pdf",
                    'attachment; filename="Poradnik_Bezpieczenstwa.pdf"',
                ),
            ):
                result = downloader.sync_one("https://www.gov.pl/attachment/example-id")

            metadata = json.loads(result.path.with_suffix(".json").read_text())

        self.assertEqual(metadata["title"], "Poradnik Bezpieczenstwa")


if __name__ == "__main__":
    unittest.main()
