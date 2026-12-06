import json
import unittest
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
        self.assertNotIn("think", payload)
        self.assertEqual(response["tool_calls"], [tool_call])

    def test_qwen3_chat_disables_slow_thinking_mode(self):
        opener = Mock()
        opener.open.return_value = FakeResponse(
            {"message": {"content": "Cześć", "tool_calls": []}}
        )

        with patch("trinitite.local_model.build_opener", return_value=opener):
            OllamaChatModel(model="qwen3:1.7b").chat(
                [{"role": "user", "content": "Cześć"}], []
            )

        payload = json.loads(opener.open.call_args.args[0].data)
        self.assertFalse(payload["think"])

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
