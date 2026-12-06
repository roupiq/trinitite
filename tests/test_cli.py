import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from trinitite import cli
from trinitite.govpl import SyncResult


class TerminalStringIO(StringIO):
    def isatty(self) -> bool:
        return True


class CliTests(unittest.TestCase):
    def test_formats_slow_download_speeds_without_rounding_to_zero(self):
        self.assertEqual(cli._format_speed(5_000), "5.0 kB/s")
        self.assertEqual(cli._format_speed(0.5), "<1 B/s")

    def test_sync_gov_downloads_configured_sources_to_shared_data_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_root = Path(temporary_directory)
            source = "https://www.gov.pl/web/rcb"
            output = StringIO()
            with (
                patch.dict("os.environ", {"TRINITITE_DATA_DIR": str(data_root)}),
                patch("trinitite.cli.GovPlDownloader") as downloader_class,
                patch("trinitite.cli.load_sources", return_value=[source]),
                redirect_stdout(output),
            ):
                downloader = downloader_class.return_value
                downloader.sync_one.return_value = SyncResult(
                    source,
                    "downloaded",
                    data_root / "govpl" / "rcb.html",
                )

                exit_code = cli.main(["sync-gov"])

        downloader_class.assert_called_once_with(data_root / "govpl")
        downloader.sync_one.assert_called_once()
        self.assertEqual(downloader.sync_one.call_args.args, (source,))
        self.assertTrue(
            callable(downloader.sync_one.call_args.kwargs["progress_callback"])
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            output.getvalue(),
            "Progress (current/total) | Downloaded | Unchanged | "
            "Ignored HTTP | Not downloaded: too large | "
            "Not downloaded: other reasons | Speed\n"
            "1/1 | 1 | 0 | 0 | 0 | 0 | 0 B/s\n",
        )

    def test_sync_gov_continues_after_an_error_and_reports_all_sources(self):
        sources = ["https://example.org/one", "https://example.org/two"]
        output = StringIO()
        with (
            patch("trinitite.cli.GovPlDownloader") as downloader_class,
            patch("trinitite.cli.load_sources", return_value=sources),
            redirect_stdout(output),
        ):
            downloader = downloader_class.return_value
            downloader.sync_one.side_effect = [
                SyncResult(
                    sources[0],
                    "error",
                    message="too large",
                    error_code="too_large",
                ),
                SyncResult(sources[1], "downloaded"),
            ]

            exit_code = cli.main(["sync-gov"])

        self.assertEqual(
            [call.args[0] for call in downloader.sync_one.call_args_list],
            sources,
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(output.getvalue().count("\n"), 3)
        self.assertIn("2/2 | 1 | 0 | 0 | 1 | 0 | 0 B/s", output.getvalue())
        self.assertIn("Failure reasons: 1x too large", output.getvalue())
        self.assertNotIn(sources[0], output.getvalue())
        self.assertNotIn(sources[1], output.getvalue())

    def test_sync_gov_ignores_configured_http_status_errors(self):
        sources = [
            "https://example.org/forbidden",
            "https://example.org/missing",
            "https://example.org/cloudflare",
        ]
        output = StringIO()
        with (
            patch.dict("os.environ", {"TRINITITE_IGNORED_HTTP_STATUS_CODES": "403,404,526"}),
            patch("trinitite.cli.GovPlDownloader") as downloader_class,
            patch("trinitite.cli.load_sources", return_value=sources),
            redirect_stdout(output),
        ):
            downloader = downloader_class.return_value
            downloader.sync_one.side_effect = [
                SyncResult(source, "error", message=f"HTTP {status}", http_status=status)
                for source, status in zip(sources, (403, 404, 526))
            ]

            exit_code = cli.main(["sync-gov"])

        self.assertEqual(exit_code, 0)
        self.assertIn("3/3 | 0 | 0 | 3 | 0 | 0 | 0 B/s", output.getvalue())
        self.assertNotIn("Failure reasons:", output.getvalue())

    def test_sync_gov_updates_one_colored_terminal_line(self):
        sources = [
            "https://example.org/downloaded",
            "https://example.org/unchanged",
            "https://example.org/forbidden",
            "https://example.org/large",
            "https://example.org/error",
        ]
        output = TerminalStringIO()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("trinitite.cli.GovPlDownloader") as downloader_class,
            patch("trinitite.cli.load_sources", return_value=sources),
            redirect_stdout(output),
        ):
            downloader = downloader_class.return_value
            results = {
                sources[0]: SyncResult(sources[0], "downloaded"),
                sources[1]: SyncResult(sources[1], "unchanged"),
                sources[2]: SyncResult(
                    sources[2],
                    "error",
                    message="HTTP 403: Forbidden",
                    http_status=403,
                ),
                sources[3]: SyncResult(
                    sources[3],
                    "error",
                    message="Response exceeds 30000000 bytes",
                    error_code="too_large",
                ),
                sources[4]: SyncResult(sources[4], "error", message="network error"),
            }

            def sync_with_progress(source, *, progress_callback):
                if source == sources[0]:
                    progress_callback(2_500_000, 1.0)
                return results[source]

            downloader.sync_one.side_effect = sync_with_progress

            exit_code = cli.main(["sync-gov"])

        text = output.getvalue()
        self.assertEqual(exit_code, 1)
        self.assertEqual(text.count("\n"), 3)
        self.assertIn("\r\033[2K", text)
        self.assertIn("\033[32mDownloaded\033[0m", text)
        self.assertIn("\033[36mUnchanged\033[0m", text)
        self.assertIn("\033[90mIgnored HTTP\033[0m", text)
        self.assertIn("\033[33mNot downloaded: too large\033[0m", text)
        self.assertIn(
            "\033[31mNot downloaded: other reasons\033[0m",
            text,
        )
        self.assertIn("\033[35mSpeed\033[0m", text)
        self.assertIn("1/5 | \033[32m1\033[0m | \033[36m0\033[0m", text)
        self.assertIn(
            "5/5 | \033[32m1\033[0m | \033[36m1\033[0m | \033[90m1\033[0m | "
            "\033[33m1\033[0m | \033[31m1\033[0m | "
            "\033[35m2.50 MB/s\033[0m",
            text,
        )
        self.assertIn("\033[33m1\033[0m | \033[31m1\033[0m", text)
        self.assertIn(
            "Failure reasons: 1x Response exceeds 30000000 bytes; "
            "1x network error",
            text,
        )
        for source in sources:
            self.assertNotIn(source, text)


if __name__ == "__main__":
    unittest.main()
