import asyncio
import tempfile
import unittest
from pathlib import Path

from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.reports import ReportStore


class StubModel:
    def __init__(self, content: str) -> None:
        self.content = content
        self.messages = None

    def chat(self, messages, tools):
        self.messages = messages
        return {"content": self.content}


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

    def test_agent_answers_from_general_knowledge_when_no_files_match(self):
        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            model = StubModel("Ogólna odpowiedź modelu.")
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory)),
                model=model,
            )

            response = asyncio.run(
                agent.answer(
                    "Pytanie bez lokalnego źródła",
                    authorize_report=authorize_report,
                    on_tool_update=on_tool_update,
                )
            )

        self.assertIn("Ogólna odpowiedź modelu.", response)
        self.assertIn("Nie znaleziono pasujących plików", response)
        self.assertIn("nie została zweryfikowana", response)
        self.assertNotIn("Źródła lokalne:", response)
        self.assertIsNotNone(model.messages)

    def test_agent_keeps_citations_when_local_files_match(self):
        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            Path(temporary_directory, "blackout.txt").write_text(
                "Use a torch during a blackout.", encoding="utf-8"
            )
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory)),
                model=StubModel("Use a torch."),
            )

            response = asyncio.run(
                agent.answer(
                    "blackout torch",
                    authorize_report=authorize_report,
                    on_tool_update=on_tool_update,
                )
            )

        self.assertIn("Use a torch.", response)
        self.assertIn("Źródła lokalne:", response)
        self.assertIn("[S1]", response)
        self.assertNotIn("Nie znaleziono pasujących plików", response)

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
