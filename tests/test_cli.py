import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from trinitite import cli
from trinitite.govpl import SyncResult, load_sources


class CliTests(unittest.TestCase):
    def test_sync_gov_downloads_configured_sources_to_shared_data_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_root = Path(temporary_directory)
            with (
                patch.dict("os.environ", {"TRINITITE_DATA_DIR": str(data_root)}),
                patch("trinitite.cli.GovPlDownloader") as downloader_class,
                redirect_stdout(StringIO()),
            ):
                downloader = downloader_class.return_value
                downloader.sync_all.return_value = [
                    SyncResult(
                        "https://www.gov.pl/web/rcb",
                        "downloaded",
                        data_root / "govpl" / "rcb.html",
                    )
                ]

                exit_code = cli.main(["sync-gov"])

        downloader_class.assert_called_once_with(data_root / "govpl")
        downloader.sync_all.assert_called_once_with(load_sources(cli.DEFAULT_SOURCES))
        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
