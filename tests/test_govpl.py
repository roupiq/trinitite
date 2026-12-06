import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from trinitite.govpl import GovPlDownloader


class FakeResponse:
    def __init__(
        self,
        content: bytes,
        content_type: str = "text/html; charset=utf-8",
        content_disposition: str | None = None,
    ) -> None:
        self.content = content
        self.headers = {
            "ETag": '"v1"',
            "Last-Modified": "Sat, 05 Dec 2026 12:00:00 GMT",
            "Content-Type": content_type,
        }
        if content_disposition:
            self.headers["Content-Disposition"] = content_disposition

    def read(self, size: int = -1) -> bytes:
        return self.content[:size]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class GovPlDownloaderTests(unittest.TestCase):
    def test_downloads_source_and_persists_validator_metadata(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch("trinitite.govpl.urlopen", return_value=FakeResponse(b"<p>RCB</p>")):
                result = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(result.status, "downloaded")
            self.assertEqual(result.path.read_bytes(), b"<p>RCB</p>")
            metadata = (result.path.parent / f"{result.path.stem}.json").read_text()
            self.assertIn('"etag": "\\"v1\\""', metadata)

    def test_304_keeps_existing_cached_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch("trinitite.govpl.urlopen", return_value=FakeResponse(b"cached")):
                first = downloader.sync_one("https://www.gov.pl/web/rcb")
            with patch(
                "trinitite.govpl.urlopen",
                side_effect=HTTPError(
                    "https://www.gov.pl/web/rcb", 304, "Not Modified", {}, None
                ),
            ):
                second = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(second.status, "unchanged")
            self.assertEqual(second.path, first.path)
            self.assertEqual(second.path.read_bytes(), b"cached")

    def test_rejects_non_govpl_urls_without_network_access(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            with patch("trinitite.govpl.urlopen") as mock_urlopen:
                result = downloader.sync_one("https://example.com/data")

            self.assertEqual(result.status, "error")
            mock_urlopen.assert_not_called()

    def test_reports_oversized_download_without_replacing_cache(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory), max_bytes=3)
            with patch("trinitite.govpl.urlopen", return_value=FakeResponse(b"large")):
                result = downloader.sync_one("https://www.gov.pl/web/rcb")

            self.assertEqual(result.status, "error")
            self.assertIn("exceeds", result.message)
            self.assertEqual(list(Path(temporary_directory).glob("*.html")), [])

    def test_detects_extensionless_govpl_pdf_attachment(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            downloader = GovPlDownloader(Path(temporary_directory))
            pdf = b"%PDF-1.7\nexample"
            with patch(
                "trinitite.govpl.urlopen",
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
                "trinitite.govpl.urlopen",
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
