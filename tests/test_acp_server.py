import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path

from trinitite.acp_server import ACPServer, AgentSession, _prompt_text
from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase


class FakeModel:
    def chat(self, messages, tools=None):
        self.messages = messages
        self.tools = tools
        return {"content": "Odpowiedź lokalnego modelu.", "tool_calls": []}

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


class ACPServerTests(unittest.TestCase):
    def test_initialize_and_session_new_follow_acp_v1(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            reader = io.StringIO(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "initialize",
                                "params": {
                                    "protocolVersion": 1,
                                    "clientCapabilities": {},
                                },
                            }
                        ),
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 2,
                                "method": "session/new",
                                "params": {
                                    "cwd": str(root),
                                    "mcpServers": [],
                                },
                            }
                        ),
                    ]
                )
                + "\n"
            )
            writer = io.StringIO()
            server = ACPServer(reader=reader, writer=writer, model=FakeModel())

            asyncio.run(server.run())

            messages = [json.loads(line) for line in writer.getvalue().splitlines()]
            initialize = next(message for message in messages if message.get("id") == 1)
            new_session = next(message for message in messages if message.get("id") == 2)
            self.assertEqual(initialize["result"]["protocolVersion"], 1)
            self.assertEqual(
                initialize["result"]["agentCapabilities"]["promptCapabilities"][
                    "embeddedContext"
                ],
                False,
            )
            self.assertIn(new_session["result"]["sessionId"], server.sessions)

    def test_prompt_runs_agent_and_emits_acp_updates(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            writer = io.StringIO()
            server = ACPServer(reader=io.StringIO(), writer=writer, model=FakeModel())
            session_id = "session-test"
            server.sessions[session_id] = AgentSession(
                session_id=session_id,
                cwd=root,
                agent=CrisisAgent(
                    LocalKnowledgeBase(root / "empty"),
                    model=FakeModel(),
                ),
            )
            message = {
                "id": 7,
                "params": {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": "Cześć"}],
                },
            }

            asyncio.run(server._handle_prompt(message))

            messages = [json.loads(line) for line in writer.getvalue().splitlines()]
            updates = [
                message["params"]["update"]
                for message in messages
                if message.get("method") == "session/update"
            ]
            self.assertEqual(
                [update["sessionUpdate"] for update in updates],
                ["user_message_chunk", "tool_call", "tool_call_update",
                 "tool_call_update", "agent_message_chunk"],
            )
            self.assertEqual(
                next(message for message in messages if message.get("id") == 7)[
                    "result"
                ]["stopReason"],
                "end_turn",
            )
            self.assertEqual(server.sessions[session_id].history[-1]["role"], "assistant")

    def test_permission_requires_explicit_one_time_approval(self):
        writer = io.StringIO()
        server = ACPServer(reader=io.StringIO(), writer=writer, model=FakeModel())

        async def request_with(response):
            pending = asyncio.create_task(
                server._request_permission(
                    "session-test",
                    "tool-test",
                    "save_report",
                    {"content": "Test"},
                    "Zapisz raport",
                )
            )
            await asyncio.sleep(0)
            request = json.loads(writer.getvalue().splitlines()[-1])
            self.assertEqual(request["method"], "session/request_permission")
            server._handle_response({"id": request["id"], "result": response})
            return await pending

        self.assertTrue(
            asyncio.run(
                request_with(
                    {
                        "outcome": {
                            "outcome": "selected",
                            "optionId": "allow-once",
                        }
                    }
                )
            )
        )
        self.assertFalse(
            asyncio.run(
                request_with(
                    {
                        "outcome": {
                            "outcome": "selected",
                            "optionId": "reject-once",
                        }
                    }
                )
            )
        )
        self.assertFalse(asyncio.run(request_with({"outcome": {"outcome": "cancelled"}})))

    def test_prompt_supports_text_and_resource_links_only(self):
        prompt = _prompt_text(
            [
                {"type": "text", "text": "Sprawdź to."},
                {
                    "type": "resource_link",
                    "uri": "file:///tmp/report.txt",
                    "name": "report.txt",
                },
            ]
        )
        self.assertIn("Sprawdź to.", prompt)
        self.assertIn("report.txt", prompt)
        with self.assertRaises(ValueError):
            _prompt_text([{"type": "image"}])


if __name__ == "__main__":
    unittest.main()
