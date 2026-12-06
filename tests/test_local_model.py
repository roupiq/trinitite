import unittest
from unittest.mock import patch

from trinitite.local_model import LocalModelError, OllamaClient


class OllamaClientTests(unittest.TestCase):
    def setUp(self):
        self.client = OllamaClient(
            model="qwen3:1.7b",
            base_url="http://127.0.0.1:11434",
        )

    def test_mobile_sized_qwen_model_is_the_default(self):
        with patch.dict("os.environ", {}, clear=True):
            client = OllamaClient(base_url="http://127.0.0.1:11434")
        self.assertEqual(client.model, "qwen3:1.7b")
        self.assertEqual(client.embedding_model, "nomic-embed-text")
        self.assertEqual(client.num_ctx, 8192)

    def test_is_available_checks_for_configured_model(self):
        with patch.object(
            self.client,
            "_request",
            return_value={"models": [{"name": "qwen3:1.7b:latest"}]},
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

        self.assertEqual(
            response,
            {
                **ollama_response["message"],
                "tools_supported": True,
            },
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

    def test_remote_ollama_endpoint_is_rejected(self):
        with self.assertRaises(LocalModelError):
            OllamaClient(base_url="http://example.com:11434")

    def test_chat_retries_without_tools_when_bielik_rejects_them(self):
        messages = [{"role": "system", "content": "Answer accurately."}]
        tools = [{"type": "function", "function": {"name": "plan_route"}}]
        with patch.object(
            self.client,
            "_request",
            side_effect=[
                LocalModelError(
                    "Ollama returned HTTP 400: Bielik does not support tools"
                ),
                {"message": {"content": "Nie mogę wyznaczyć trasy.", "tool_calls": []}},
            ],
        ) as request:
            response = self.client.chat(messages, tools)

        self.assertEqual(response["tools_supported"], False)
        self.assertEqual(request.call_count, 2)
        first_payload = request.call_args_list[0].kwargs["payload"]
        second_payload = request.call_args_list[1].kwargs["payload"]
        self.assertEqual(first_payload["tools"], tools)
        self.assertNotIn("tools", second_payload)
        self.assertIn("cannot call tools", second_payload["messages"][0]["content"])

    def test_chat_does_not_retry_other_http_errors(self):
        with patch.object(
            self.client,
            "_request",
            side_effect=LocalModelError("Ollama returned HTTP 400: invalid JSON"),
        ) as request:
            with self.assertRaisesRegex(LocalModelError, "invalid JSON"):
                self.client.chat([{"role": "user", "content": "Question"}], [{}])
        request.assert_called_once()

    def test_chat_remembers_models_without_tool_support(self):
        with patch.object(
            self.client,
            "_request",
            side_effect=[
                LocalModelError("Bielik does not support tools"),
                {"message": {"content": "Answer"}},
                {"message": {"content": "Answer"}},
            ],
        ) as request:
            self.client.chat([{"role": "user", "content": "Question"}], [{}])
            self.client.chat([{"role": "user", "content": "Another"}], [{}])
        self.assertEqual(request.call_count, 3)
        self.assertNotIn("tools", request.call_args.kwargs["payload"])

    def test_embed_uses_the_configured_local_embedding_model(self):
        with patch.object(
            self.client,
            "_request",
            return_value={"embeddings": [[0.1, 0.2]]},
        ) as request:
            embeddings = self.client.embed(["local passage"])
        self.assertEqual(embeddings, [[0.1, 0.2]])
        self.assertEqual(request.call_args.args[0], "/api/embed")
        self.assertEqual(
            request.call_args.kwargs["payload"],
            {"model": "nomic-embed-text", "input": ["local passage"]},
        )

    def test_health_requires_chat_and_embedding_models(self):
        with patch.object(
            self.client,
            "_request",
            return_value={"models": [{"name": "qwen3:1.7b"}]},
        ):
            status = self.client.health()
        self.assertTrue(status["chat_model_available"])
        self.assertFalse(status["embedding_model_available"])
        self.assertFalse(status["model_available"])
        self.assertIn("nomic-embed-text", status["error"])


if __name__ == "__main__":
    unittest.main()
