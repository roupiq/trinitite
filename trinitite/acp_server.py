"""ACP v1 stdio server for the local Trinitite agent."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO
from uuid import uuid4

from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.local_model import LocalModelError, OllamaClient
from trinitite.reports import ReportStore
from trinitite.routing import WarsawRouter

ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger(__name__)


@dataclass
class AgentSession:
    session_id: str
    cwd: Path
    agent: CrisisAgent
    history: list[dict[str, str]] = field(default_factory=list)


class ACPServer:
    def __init__(
        self,
        *,
        reader: TextIO | None = None,
        writer: TextIO | None = None,
        model: OllamaClient | None = None,
        router: WarsawRouter | None = None,
    ) -> None:
        self.reader = reader or sys.stdin
        self.writer = writer or sys.stdout
        self.model = model or OllamaClient()
        map_path = Path(
            os.environ.get(
                "TRINITITE_OSM_MAP", ROOT / "data" / "osm" / "warsaw_drive.json.gz"
            )
        )
        self.router = router or WarsawRouter(map_path)
        self.initialized = False
        self.sessions: dict[str, AgentSession] = {}
        self._write_lock = asyncio.Lock()
        self._next_request_id = 1
        self._pending_requests: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._permission_sessions: dict[int, str] = {}
        self._prompt_tasks: dict[str, asyncio.Task[None]] = {}

    async def run(self) -> None:
        try:
            while True:
                line = await asyncio.to_thread(self.reader.readline)
                if not line:
                    break
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    await self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": "Parse error"},
                        }
                    )
                    continue
                if not isinstance(message, dict):
                    await self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": -32600,
                                "message": "Invalid JSON-RPC request",
                            },
                        }
                    )
                    continue
                if "method" in message:
                    await self._handle_method(message)
                else:
                    self._handle_response(message)
        finally:
            for future in self._pending_requests.values():
                if not future.done():
                    future.set_result(
                        {"outcome": {"outcome": "cancelled"}}
                    )
            for task in self._prompt_tasks.values():
                if not task.done():
                    task.cancel()
            if self._prompt_tasks:
                await asyncio.gather(
                    *self._prompt_tasks.values(), return_exceptions=True
                )

    async def _handle_method(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            if "id" in message:
                await self._write_error(
                    request_id, -32600, "Invalid JSON-RPC request"
                )
            return

        if method == "session/cancel":
            session_id = params.get("sessionId")
            task = self._prompt_tasks.get(session_id)
            if task is not None and not task.done():
                self._cancel_permission_requests(session_id)
                task.cancel()
            if "id" in message:
                await self._write_result(request_id, {})
            return

        if method == "session/prompt" and "id" in message:
            session_id = params.get("sessionId")
            if not isinstance(session_id, str) or session_id not in self.sessions:
                await self._write_error(request_id, -32002, "Unknown session")
                return
            active = self._prompt_tasks.get(session_id)
            if active is not None and not active.done():
                await self._write_error(
                    request_id, -32600, "A prompt is already active for this session"
                )
                return
            task = asyncio.create_task(self._handle_prompt(message))
            self._prompt_tasks[session_id] = task
            return

        if "id" not in message:
            return
        try:
            result = await self._request_result(method, params)
        except ACPRequestError as error:
            await self._write_error(request_id, error.code, error.message)
        except Exception:
            logger.exception("ACP request failed: %s", method)
            await self._write_error(request_id, -32603, "Internal agent error")
        else:
            await self._write_result(request_id, result)

    async def _request_result(
        self, method: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        if method == "initialize":
            if self.initialized:
                raise ACPRequestError(-32600, "Connection is already initialized")
            if params.get("protocolVersion") != 1:
                raise ACPRequestError(
                    -32602, "Only ACP protocol version 1 is supported"
                )
            self.initialized = True
            return {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "loadSession": False,
                    "promptCapabilities": {
                        "image": False,
                        "audio": False,
                        "embeddedContext": False,
                    },
                },
                "agentInfo": {
                    "name": "trinitite",
                    "title": "Trinitite local crisis assistant",
                    "version": "0.1.0",
                },
                "authMethods": [],
            }
        if not self.initialized:
            raise ACPRequestError(-32002, "Initialize the ACP connection first")
        if method == "session/new":
            cwd_value = params.get("cwd")
            servers = params.get("mcpServers")
            if (
                not isinstance(cwd_value, str)
                or not Path(cwd_value).is_absolute()
                or not isinstance(servers, list)
            ):
                raise ACPRequestError(
                    -32602, "session/new requires an absolute cwd and mcpServers list"
                )
            if servers:
                raise ACPRequestError(
                    -32602, "This offline agent does not connect to MCP servers"
                )
            cwd = Path(cwd_value).resolve()
            data_directory = Path(
                os.environ.get("TRINITITE_DATA_DIR", cwd / "data" / "govpl")
            ).expanduser()
            reports_path = Path(
                os.environ.get(
                    "TRINITITE_REPORTS_DB", cwd / "data" / "reports.sqlite3"
                )
            ).expanduser()
            session_id = uuid4().hex
            self.sessions[session_id] = AgentSession(
                session_id=session_id,
                cwd=cwd,
                agent=CrisisAgent(
                    LocalKnowledgeBase(data_directory),
                    reports=ReportStore(reports_path),
                    model=self.model,
                    router=self.router,
                ),
            )
            return {"sessionId": session_id}
        raise ACPRequestError(-32601, f"Method not found: {method}")

    async def _handle_prompt(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        params = message.get("params", {})
        session_id = params.get("sessionId")
        session = self.sessions[session_id]
        try:
            prompt = _prompt_text(params.get("prompt"))
            user_message_id = uuid4().hex
            await self._notify(
                session_id,
                {
                    "sessionUpdate": "user_message_chunk",
                    "messageId": user_message_id,
                    "content": {"type": "text", "text": prompt},
                },
            )
            tool_calls: dict[str, tuple[str, dict[str, Any]]] = {}

            async def authorize_change(call_id: str, description: str) -> bool:
                tool_name, arguments = tool_calls.get(
                    call_id, ("save_report", {"content": description})
                )
                return await self._request_permission(
                    session_id,
                    call_id,
                    tool_name,
                    arguments,
                    description,
                )

            async def on_tool_update(
                call_id: str,
                name: str,
                arguments: dict[str, Any],
                result: str | None,
                status: str,
            ) -> None:
                tool_calls[call_id] = (name, arguments)
                if status == "in_progress" and result is None:
                    await self._notify(
                        session_id,
                        {
                            "sessionUpdate": "tool_call",
                            "toolCallId": call_id,
                            "title": _tool_title(name, arguments),
                            "name": name,
                            "kind": _tool_kind(name),
                            "status": "pending",
                            "rawInput": arguments,
                        },
                    )
                    await self._notify(
                        session_id,
                        {
                            "sessionUpdate": "tool_call_update",
                            "toolCallId": call_id,
                            "status": "in_progress",
                        },
                    )
                    return
                update: dict[str, Any] = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": call_id,
                    "status": status,
                }
                if result is not None:
                    update["content"] = [
                        {
                            "type": "content",
                            "content": {"type": "text", "text": result},
                        }
                    ]
                    try:
                        update["rawOutput"] = json.loads(result)
                    except json.JSONDecodeError:
                        update["rawOutput"] = result
                await self._notify(session_id, update)

            answer = await session.agent.answer(
                prompt,
                authorize_report=authorize_change,
                authorize_change=authorize_change,
                on_tool_update=on_tool_update,
                history=session.history[-20:],
            )
            session.history.extend(
                [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": answer},
                ]
            )
            await self._notify(
                session_id,
                {
                    "sessionUpdate": "agent_message_chunk",
                    "messageId": uuid4().hex,
                    "content": {"type": "text", "text": answer},
                },
            )
            await self._write_result(request_id, {"stopReason": "end_turn"})
        except asyncio.CancelledError:
            await self._write_result(request_id, {"stopReason": "cancelled"})
        except (ValueError, LocalModelError) as error:
            await self._write_error(request_id, -32603, str(error))
        except Exception:
            logger.exception("ACP prompt failed")
            await self._write_error(request_id, -32603, "Internal agent error")
        finally:
            if session_id in self._prompt_tasks:
                self._prompt_tasks.pop(session_id, None)

    async def _request_permission(
        self,
        session_id: str,
        tool_call_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        description: str,
    ) -> bool:
        request_id = self._next_request_id
        self._next_request_id += 1
        future = asyncio.get_running_loop().create_future()
        self._pending_requests[request_id] = future
        self._permission_sessions[request_id] = session_id
        await self._write(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "session/request_permission",
                "params": {
                    "sessionId": session_id,
                    "toolCall": {
                        "toolCallId": tool_call_id,
                        "title": _tool_title(tool_name, arguments),
                        "kind": "edit",
                        "status": "in_progress",
                        "rawInput": {"description": description, **arguments},
                    },
                    "options": [
                        {
                            "optionId": "allow-once",
                            "name": "Zezwól jednorazowo",
                            "kind": "allow_once",
                        },
                        {
                            "optionId": "reject-once",
                            "name": "Odrzuć",
                            "kind": "reject_once",
                        },
                    ],
                },
            }
        )
        try:
            response = await asyncio.wait_for(future, timeout=300)
        except TimeoutError:
            return False
        finally:
            self._pending_requests.pop(request_id, None)
            self._permission_sessions.pop(request_id, None)
        outcome = response.get("outcome")
        return (
            isinstance(outcome, dict)
            and outcome.get("outcome") == "selected"
            and outcome.get("optionId") == "allow-once"
        )

    async def _notify(self, session_id: str, update: dict[str, Any]) -> None:
        await self._write(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": session_id, "update": update},
            }
        )

    async def _write_result(self, request_id: Any, result: dict[str, Any]) -> None:
        await self._write(
            {"jsonrpc": "2.0", "id": request_id, "result": result}
        )

    async def _write_error(self, request_id: Any, code: int, message: str) -> None:
        await self._write(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": code, "message": message},
            }
        )

    async def _write(self, message: dict[str, Any]) -> None:
        encoded = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        async with self._write_lock:
            self.writer.write(encoded + "\n")
            self.writer.flush()

    def _handle_response(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, int):
            return
        future = self._pending_requests.get(request_id)
        if future is None or future.done():
            return
        if "error" in message:
            future.set_result({"outcome": {"outcome": "cancelled"}})
        else:
            result = message.get("result")
            future.set_result(result if isinstance(result, dict) else {})

    def _cancel_permission_requests(self, session_id: str) -> None:
        for request_id, permission_session in self._permission_sessions.items():
            if permission_session == session_id:
                future = self._pending_requests.get(request_id)
                if future is not None and not future.done():
                    future.set_result({"outcome": {"outcome": "cancelled"}})


class ACPRequestError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _prompt_text(content: Any) -> str:
    if not isinstance(content, list):
        raise ValueError("session/prompt requires a prompt content list.")
    parts = []
    for block in content:
        if not isinstance(block, dict):
            raise ValueError("Invalid prompt content block.")
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "resource_link":
            name = block.get("name", "unnamed resource")
            description = block.get("description")
            parts.append(
                f"Resource link: {name} ({block.get('uri', 'no URI')})"
                + (f"\nDescription: {description}" if description else "")
            )
        else:
            raise ValueError(
                f"Unsupported ACP prompt content type: {block.get('type')!r}"
            )
    prompt = "\n".join(part for part in parts if part).strip()
    if not prompt:
        raise ValueError("session/prompt content must not be empty.")
    return prompt


def _tool_title(name: str, arguments: dict[str, Any]) -> str:
    if name == "search_knowledge":
        return "Przeszukaj lokalną bazę wiedzy"
    if name == "search_map":
        return f"Wyszukaj w mapie OSM: {arguments.get('query', '')}"
    if name == "plan_route":
        return (
            f"Wyznacz trasę: {arguments.get('origin', '?')} → "
            f"{arguments.get('destination', '?')}"
        )
    if name == "save_report":
        content = str(arguments.get("content", ""))
        preview = content[:80] + ("…" if len(content) > 80 else "")
        return f"Zapisz lokalny raport: {preview}"
    if name == "report_road_closure":
        return f"Zapisz zamknięcie drogi: {arguments.get('road_name', '?')}"
    if name == "clear_road_closure":
        return f"Usuń zamknięcie drogi: {arguments.get('road_name', '?')}"
    if name == "list_road_closures":
        return "Pokaż zgłoszone zamknięcia dróg"
    return f"Uruchom narzędzie {name}"


def _tool_kind(name: str) -> str:
    if name in {"search_knowledge", "search_map", "list_road_closures"}:
        return "search"
    if name in {"save_report", "report_road_closure", "clear_road_closure"}:
        return "edit"
    return "other"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Trinitite as an ACP stdio agent.")
    parser.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    try:
        asyncio.run(ACPServer().run())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
