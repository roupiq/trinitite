import tempfile
import unittest
from pathlib import Path

from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.reports import ReportStore


class PrototypeTests(unittest.TestCase):
    def test_agent_returns_local_source_and_omits_script_text(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "blackout.html"
            source.write_text(
                "<p>Prepare a torch for a blackout.</p><script>fake secret</script>",
                encoding="utf-8",
            )

            response = CrisisAgent(LocalKnowledgeBase(Path(temporary_directory))).ask(
                "blackout"
            )

            self.assertIn("blackout.html", response)
            self.assertIn("Prepare a torch", response)
            self.assertNotIn("fake secret", response)

    def test_search_ignores_shared_navigation_and_returns_relevant_heading(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "blackout.html").write_text(
                "<nav>blackout powódź ewakuacja</nav>"
                "<article><h2>Długotrwały blackout</h2>"
                "<p>Prepare battery lighting.</p></article>",
                encoding="utf-8",
            )
            (root / "flood.html").write_text(
                "<nav>blackout powódź ewakuacja</nav>"
                "<article><h2>Powódź</h2><p>Move valuables upstairs.</p></article>",
                encoding="utf-8",
            )

            results = LocalKnowledgeBase(root).search(
                "Jak przygotować się na długotrwały blackout? "
                "Odpowiedz krótko na podstawie źródeł."
            )

            self.assertEqual(Path(results[0].source).name, "blackout.html")
            self.assertEqual(results[0].section, "Długotrwały blackout")

    def test_report_is_available_after_reopening_store(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "reports.sqlite3"
            report_id = ReportStore(database).save("Power outage at site A")

            rows = ReportStore(database).list_recent()

            self.assertEqual(rows[0][0], report_id)
            self.assertEqual(rows[0][2], "Power outage at site A")


if __name__ == "__main__":
    unittest.main()
