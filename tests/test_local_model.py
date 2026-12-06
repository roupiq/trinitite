import json
import unittest
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import Mock, patch

from trinitite.local_model import LocalModelError, OllamaChatModel


class FakeResponse:
    def __init__(self, content: dict) -> None:
        self.content = json.dumps(content).encode("utf-8")

    def read(self, size: int = -1) -> bytes:
        return self.content[:size]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class LocalModelTests(unittest.TestCase):
    def test_chat_sends_messages_and_tools_to_loopback_ollama(self):
        tool_call = {
            "function": {
                "name": "search_knowledge",
                "arguments": {"query": "blackout"},
            }
        }
        opener = Mock()
        opener.open.return_value = FakeResponse(
            {
                "message": {
                    "content": "",
                    "tool_calls": [tool_call],
                }
            }
        )
        messages = [{"role": "user", "content": "blackout"}]
        tools = [{"type": "function"}]

        with patch("trinitite.local_model.build_opener", return_value=opener):
            model = OllamaChatModel()
            response = model.chat(messages, tools)

        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(payload["model"], "llama3.2:1b")
        self.assertEqual(payload["messages"], messages)
        self.assertEqual(payload["tools"], tools)
        self.assertFalse(payload["stream"])
        self.assertEqual(response["tool_calls"], [tool_call])
        self.assertTrue(response["tools_supported"])

    def test_chat_retries_without_tools_when_model_rejects_them(self):
        opener = Mock()
        opener.open.side_effect = [
            HTTPError(
                "http://127.0.0.1:11434/api/chat",
                400,
                "Bad Request",
                {},
                BytesIO(
                    b'{"error":"bielik does not support tools"}'
                ),
            ),
            FakeResponse({"message": {"content": "Answer"}}),
        ]
        messages = [
            {"role": "system", "content": "Use local tools when needed."},
            {"role": "user", "content": "Question"},
        ]

        with patch("trinitite.local_model.build_opener", return_value=opener):
            model = OllamaChatModel(model="bielik")
            response = model.chat(messages, [{"type": "function"}])

        self.assertEqual(response["content"], "Answer")
        self.assertFalse(response["tools_supported"])
        self.assertEqual(opener.open.call_count, 2)
        first_payload = json.loads(opener.open.call_args_list[0].args[0].data)
        retry_payload = json.loads(opener.open.call_args_list[1].args[0].data)
        self.assertIn("tools", first_payload)
        self.assertNotIn("tools", retry_payload)
        self.assertIn("cannot call tools", retry_payload["messages"][0]["content"])
        self.assertIn("Use local tools when needed.", messages[0]["content"])

    def test_chat_does_not_retry_unrelated_http_errors(self):
        opener = Mock()
        opener.open.side_effect = HTTPError(
            "http://127.0.0.1:11434/api/chat",
            400,
            "Bad Request",
            {},
            BytesIO(b'{"error":"invalid request"}'),
        )

        with patch("trinitite.local_model.build_opener", return_value=opener):
            model = OllamaChatModel(model="bielik")
            with self.assertRaisesRegex(LocalModelError, "invalid request"):
                model.chat([{"role": "user", "content": "Question"}], [{"type": "function"}])

        self.assertEqual(opener.open.call_count, 1)

    def test_remote_ollama_url_is_rejected(self):
        with self.assertRaises(LocalModelError):
            OllamaChatModel(base_url="http://example.com:11434")

    def test_embed_sends_passages_to_the_configured_local_embedding_model(self):
        opener = Mock()
        opener.open.return_value = FakeResponse(
            {"embeddings": [[0.1, 0.2], [0.3, 0.4]]}
        )

        with patch("trinitite.local_model.build_opener", return_value=opener):
            model = OllamaChatModel(embedding_model="nomic-embed-text")
            embeddings = model.embed(["first passage", "second passage"])

        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/embed")
        self.assertEqual(payload["model"], "nomic-embed-text")
        self.assertEqual(payload["input"], ["first passage", "second passage"])
        self.assertEqual(embeddings, [[0.1, 0.2], [0.3, 0.4]])

    def test_health_reports_when_model_has_not_been_pulled(self):
        opener = Mock()
        opener.open.return_value = FakeResponse({"models": []})

        with patch("trinitite.local_model.build_opener", return_value=opener):
            status = OllamaChatModel().health()

        self.assertTrue(status["connected"])
        self.assertFalse(status["model_available"])
        self.assertFalse(status["embedding_model_available"])
        self.assertIn("make model", status["error"])

    def test_health_requires_both_chat_and_embedding_models(self):
        opener = Mock()
        opener.open.return_value = FakeResponse(
            {"models": [{"name": "llama3.2:1b"}]}
        )

        with patch("trinitite.local_model.build_opener", return_value=opener):
            status = OllamaChatModel().health()

        self.assertTrue(status["chat_model_available"])
        self.assertFalse(status["embedding_model_available"])
        self.assertFalse(status["model_available"])
        self.assertIn("nomic-embed-text", status["error"])


if __name__ == "__main__":
    unittest.main()
