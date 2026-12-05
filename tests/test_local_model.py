import unittest
from unittest.mock import patch

from trinitite.local_model import OllamaClient


class OllamaClientTests(unittest.TestCase):
    def setUp(self):
        self.client = OllamaClient(
            model="qwen2.5-0.5b-instruct",
            base_url="http://127.0.0.1:11434",
        )

    def test_is_available_checks_for_configured_model(self):
        with patch.object(
            self.client,
            "_request",
            return_value={"models": [{"name": "qwen2.5-0.5b-instruct:latest"}]},
        ):
            self.assertTrue(self.client.is_available())

    def test_chat_sends_messages_and_normalizes_ollama_response(self):
        messages = [{"role": "user", "content": "Question"}]
        tools = [{"type": "function", "function": {"name": "search_knowledge"}}]
        ollama_response = {
            "message": {
                "content": "Answer",
                "tool_calls": [{"function": {"name": "search_knowledge"}}],
            }
        }

        with patch.object(self.client, "_request", return_value=ollama_response) as request:
            response = self.client.chat(messages, tools)

        self.assertEqual(response, ollama_response["message"])
        self.assertEqual(request.call_args.args[0], "/api/chat")
        self.assertEqual(request.call_args.kwargs["payload"]["model"], self.client.model)
        self.assertEqual(request.call_args.kwargs["payload"]["messages"], messages)
        self.assertEqual(request.call_args.kwargs["payload"]["tools"], tools)

    def test_remote_ollama_endpoint_is_rejected(self):
        with self.assertRaises(ValueError):
            OllamaClient(base_url="http://example.com:11434")


if __name__ == "__main__":
    unittest.main()
