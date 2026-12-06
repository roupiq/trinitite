import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.local_model import LocalModelError
from trinitite.reports import ReportStore


class StubModel:
    def __init__(self, content: str) -> None:
        self.content = content
        self.messages = None

    def chat(self, messages, tools):
        self.messages = messages
        return {"content": self.content}

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


class SequenceModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = 0

    def chat(self, messages, tools):
        self.calls += 1
        return next(self.responses)

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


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

            self.assertIn("blackout", response)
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

    def test_agent_warns_when_model_cannot_call_tools(self):
        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory)),
                model=SequenceModel(
                    [
                        {
                            "content": "General answer.",
                            "tools_supported": False,
                        }
                    ]
                ),
            )

            response = asyncio.run(
                agent.answer(
                    "Question",
                    authorize_report=authorize_report,
                    on_tool_update=on_tool_update,
                )
            )

        self.assertIn("nie obsługuje wywołań narzędzi", response)
        self.assertIn("nie zostały sprawdzone ani wykonane", response)

    def test_agent_does_not_execute_tool_calls_from_a_model_without_tool_support(self):
        tool_updates = []

        async def authorize_report(call_id, report):
            return True

        async def on_tool_update(call_id, name, arguments, result, status):
            tool_updates.append((name, status))

        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory)),
                model=SequenceModel(
                    [
                        {
                            "content": "I cannot save that report.",
                            "tools_supported": False,
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "save_report",
                                        "arguments": {"content": "Sensitive report"},
                                    }
                                }
                            ],
                        }
                    ]
                ),
                reports=ReportStore(Path(temporary_directory) / "reports.sqlite"),
            )

            response = asyncio.run(
                agent.answer(
                    "Save a report",
                    authorize_report=authorize_report,
                    on_tool_update=on_tool_update,
                )
            )

        self.assertIn("nie zostały sprawdzone ani wykonane", response)
        self.assertNotIn(("save_report", "in_progress"), tool_updates)

    def test_agent_keeps_citations_when_local_files_match(self):
        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory, "blackout.txt")
            source.write_text(
                "Use a torch during a blackout.", encoding="utf-8"
            )
            source.with_suffix(".json").write_text(
                '{"url":"https://www.gov.pl/web/rcb/blackout"}',
                encoding="utf-8",
            )
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory)),
                model=StubModel("Use a torch. [S1]"),
            )

            response = asyncio.run(
                agent.answer(
                    "blackout torch",
                    authorize_report=authorize_report,
                    on_tool_update=on_tool_update,
                )
            )

        self.assertIn("Use a torch.", response)
        self.assertIn("[S1]", response)
        self.assertNotIn("Źródła lokalne:", response)
        self.assertNotIn("https://www.gov.pl/web/rcb/blackout", response)
        self.assertNotIn(temporary_directory, response)
        self.assertNotIn("Nie znaleziono pasujących plików", response)

    def test_agent_does_not_execute_tools_on_the_last_model_round(self):
        async def authorize_report(call_id, report):
            return False

        tool_updates = []

        async def on_tool_update(call_id, name, arguments, result, status):
            tool_updates.append((name, status))

        with tempfile.TemporaryDirectory() as temporary_directory:
            model = SequenceModel(
                [
                    {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "search_map",
                                    "arguments": {"query": "Warsaw"},
                                }
                            }
                        ]
                    }
                ]
            )
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory) / "missing"),
                model=model,
            )

            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_MAX_TOOL_ROUNDS": "1",
                    "TRINITITE_MAX_TOOL_CALLS": "8",
                },
            ):
                with self.assertRaisesRegex(
                    LocalModelError, "ostatniej dostępnej turze"
                ):
                    asyncio.run(
                        agent.answer(
                            "Where is the station?",
                            authorize_report=authorize_report,
                            on_tool_update=on_tool_update,
                        )
                    )

        self.assertEqual(model.calls, 1)
        self.assertEqual(
            tool_updates,
            [
                ("search_knowledge", "in_progress"),
                ("search_knowledge", "completed"),
            ],
        )

    def test_tool_call_limit_is_configurable_and_reported_to_model(self):
        async def authorize_report(call_id, report):
            return False

        tool_updates = []

        async def on_tool_update(call_id, name, arguments, result, status):
            tool_updates.append((name, status, result))

        with tempfile.TemporaryDirectory() as temporary_directory:
            model = SequenceModel(
                [
                    {
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "search_map",
                                    "arguments": {"query": "Warsaw"},
                                }
                            }
                        ]
                    },
                    {"content": "I cannot search the map further."},
                ]
            )
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory) / "missing"),
                model=model,
            )

            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_MAX_TOOL_ROUNDS": "2",
                    "TRINITITE_MAX_TOOL_CALLS": "1",
                },
            ):
                answer = asyncio.run(
                    agent.answer(
                        "Where is the station?",
                        authorize_report=authorize_report,
                        on_tool_update=on_tool_update,
                    )
                )

        self.assertIn("I cannot search the map further.", answer)
        self.assertEqual(model.calls, 2)
        self.assertEqual(tool_updates[-1][0:2], ("search_map", "failed"))
        self.assertIn("Osiągnięto limit", tool_updates[-1][2])

    def test_invalid_tool_limits_are_rejected(self):
        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            agent = CrisisAgent(
                LocalKnowledgeBase(Path(temporary_directory) / "missing"),
                model=StubModel("Answer."),
            )
            with patch.dict("os.environ", {"TRINITITE_MAX_TOOL_ROUNDS": "0"}):
                with self.assertRaisesRegex(LocalModelError, "positive integer"):
                    asyncio.run(
                        agent.answer(
                            "Question",
                            authorize_report=authorize_report,
                            on_tool_update=on_tool_update,
                        )
                    )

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

    def test_semantic_search_ranks_passages_and_accepts_only_official_source_urls(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            lantern = root / "lighting.txt"
            lantern.write_text(
                "Keep a hand-crank lantern ready for power outages.",
                encoding="utf-8",
            )
            lantern.with_suffix(".json").write_text(
                '{"url":"https://www.gov.pl/web/rcb/power-outages"}',
                encoding="utf-8",
            )
            (root / "flood.txt").write_text(
                "Move valuables upstairs when river water rises.",
                encoding="utf-8",
            )
            (root / "flood.json").write_text(
                '{"url":"https://gov.pl.attacker.example/flood"}',
                encoding="utf-8",
            )

            def embed(texts):
                vectors = []
                for text in texts:
                    folded = text.casefold()
                    if any(term in folded for term in ("lantern", "torch", "light", "see")):
                        vectors.append([1.0, 0.0])
                    elif "river" in folded or "flood" in folded:
                        vectors.append([0.0, 1.0])
                    else:
                        vectors.append([-1.0, 0.0])
                return vectors

            results = LocalKnowledgeBase(root).search_semantic(
                "How can I see during a power cut?", embed
            )

        self.assertEqual(Path(results[0].source).name, "lighting.txt")
        self.assertEqual(
            results[0].source_url, "https://www.gov.pl/web/rcb/power-outages"
        )
        self.assertEqual(len(results), 1)

    def test_pdf_text_is_available_as_a_local_rag_passage(self):
        class FakePage:
            def extract_text(self):
                return "RCB recommends keeping a battery-powered radio."

        class FakePdfReader:
            pages = [FakePage()]
            metadata = type("FakeMetadata", (), {"title": "Poradnik Bezpieczeństwa"})()

        with tempfile.TemporaryDirectory() as temporary_directory:
            pdf = Path(temporary_directory) / "safety-guide.pdf"
            pdf.write_bytes(b"%PDF-1.7")
            with patch("trinitite.knowledge.PdfReader", return_value=FakePdfReader()):
                passages = LocalKnowledgeBase(Path(temporary_directory)).passages()

        self.assertEqual(len(passages), 1)
        self.assertIn("battery-powered radio", passages[0].text)
        self.assertEqual(passages[0].section, "safety-guide")
        self.assertEqual(passages[0].title, "Poradnik Bezpieczeństwa")

    def test_html_source_title_is_extracted_without_exposing_hashed_filename(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "d92b4a6f1c8e7390.html"
            source.write_text(
                "<html><head><title>Poradnik Bezpieczeństwa | gov.pl</title></head>"
                "<body><article><h1>Ewakuacja</h1><p>Przygotuj się.</p></article></body></html>",
                encoding="utf-8",
            )

            _, section, title = LocalKnowledgeBase._read_document(source)

        self.assertEqual(title, "Poradnik Bezpieczeństwa")
        self.assertEqual(section, "Ewakuacja")
        self.assertNotIn(source.stem, title)

    def test_pdf_title_comes_from_official_page_link_when_pdf_has_no_title(self):
        class FakePage:
            def extract_text(self):
                return "Treść poradnika."

        class FakePdfReader:
            pages = [FakePage()]
            metadata = type("FakeMetadata", (), {"title": None})()

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            attachment = root / "d9b2c786a4f6b424.pdf"
            attachment.write_bytes(b"%PDF-1.7")
            attachment.with_suffix(".json").write_text(
                '{"url":"https://www.gov.pl/attachment/guide-id"}',
                encoding="utf-8",
            )
            (root / "806fa4dafe1cf582.html").write_text(
                '<a href="https://www.gov.pl/attachment/guide-id" '
                'title="Poradnik bezpieczeństwa"><img alt="Poradnik bezpieczeństwa"></a>',
                encoding="utf-8",
            )
            (root / "806fa4dafe1cf582.json").write_text(
                '{"url":"https://www.gov.pl/web/poradnikbezpieczenstwa"}',
                encoding="utf-8",
            )
            with patch("trinitite.knowledge.PdfReader", return_value=FakePdfReader()):
                _, section, title = LocalKnowledgeBase._read_document(attachment)

        self.assertEqual(title, "Poradnik bezpieczeństwa")
        self.assertEqual(section, "Poradnik bezpieczeństwa")

    def test_default_rag_passages_are_small_and_keep_document_references(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "safety.txt"
            source.write_text(
                " ".join(
                    f"Safety instruction {index}: keep a radio ready."
                    for index in range(40)
                ),
                encoding="utf-8",
            )
            source.with_suffix(".json").write_text(
                '{"url":"https://www.gov.pl/web/rcb/safety"}',
                encoding="utf-8",
            )

            passages = LocalKnowledgeBase(root).passages()

        self.assertGreater(len(passages), 1)
        self.assertTrue(all(len(passage.text) <= 600 for passage in passages))
        self.assertIn(passages[0].text[-30:], passages[1].text)
        self.assertTrue(all(passage.source == str(source) for passage in passages))
        self.assertTrue(all(passage.section == "safety" for passage in passages))
        self.assertTrue(
            all(
                passage.source_url == "https://www.gov.pl/web/rcb/safety"
                for passage in passages
            )
        )

    def test_rag_chunk_size_is_configurable(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "long.txt").write_text(
                " ".join(f"Item {index} remains documented." for index in range(40)),
                encoding="utf-8",
            )
            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_RAG_CHUNK_SIZE": "80",
                    "TRINITITE_RAG_CHUNK_OVERLAP": "10",
                },
            ):
                passages = LocalKnowledgeBase(root).passages()

        self.assertTrue(all(len(passage.text) <= 80 for passage in passages))
        self.assertGreater(len(passages), 1)

    def test_semantic_threshold_and_result_count_are_configurable(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "closest.txt").write_text("relevant passage", encoding="utf-8")
            (root / "weaker.txt").write_text("near passage", encoding="utf-8")

            def embed(texts):
                vectors = []
                for text in texts:
                    folded = text.casefold()
                    if "relevant" in folded or "query" in folded:
                        vectors.append([1.0, 0.0])
                    elif "near" in folded:
                        vectors.append([0.6, 0.8])
                    else:
                        vectors.append([-1.0, 0.0])
                return vectors

            knowledge = LocalKnowledgeBase(root)
            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_RAG_MIN_SIMILARITY": "0.7",
                    "TRINITITE_RAG_MAX_RESULTS": "5",
                },
            ):
                above_threshold = knowledge.search_semantic("query", embed)
            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_RAG_MIN_SIMILARITY": "0.5",
                    "TRINITITE_RAG_MAX_RESULTS": "1",
                },
            ):
                capped_results = knowledge.search_semantic("query", embed)

        self.assertEqual(len(above_threshold), 1)
        self.assertEqual(Path(above_threshold[0].source).name, "closest.txt")
        self.assertEqual(len(capped_results), 1)
        self.assertEqual(Path(capped_results[0].source).name, "closest.txt")

    def test_rag_configuration_rejects_invalid_chunk_overlap(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            knowledge = LocalKnowledgeBase(Path(temporary_directory))
            with patch.dict(
                "os.environ",
                {
                    "TRINITITE_RAG_CHUNK_SIZE": "100",
                    "TRINITITE_RAG_CHUNK_OVERLAP": "100",
                },
            ):
                with self.assertRaisesRegex(ValueError, "must be smaller than"):
                    knowledge.passages()

    def test_report_is_available_after_reopening_store(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "reports.sqlite3"
            report_id = ReportStore(database).save("Power outage at site A")

            rows = ReportStore(database).list_recent()

            self.assertEqual(rows[0][0], report_id)
            self.assertEqual(rows[0][2], "Power outage at site A")


if __name__ == "__main__":
    unittest.main()
