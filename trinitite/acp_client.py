"""Small local ACP client for testing the Trinitite stdio agent."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


class ACPClientError(RuntimeError):
    pass


class LocalACPClient:
    def __init__(self, cwd: Path) -> None:
        environment = os.environ.copy()
        existing_pythonpath = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            str(ROOT)
            if not existing_pythonpath
            else os.pathsep.join((str(ROOT), existing_pythonpath))
        )
        self.process = subprocess.Popen(
            [sys.executable, "-m", "trinitite.acp_server"],
            cwd=ROOT,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.cwd = cwd.resolve()
        self.request_id = 0
        self.session_id = ""

    def start(self) -> None:
        self._request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {
                    "name": "trinitite-acp-test-client",
                    "title": "Trinitite ACP test client",
                    "version": "0.1.0",
                },
            },
        )
        result = self._request(
            "session/new",
            {"cwd": str(self.cwd), "mcpServers": []},
        )
        self.session_id = result["sessionId"]

    def prompt(self, text: str) -> str:
        if not self.session_id:
            raise ACPClientError("The ACP session has not been started.")
        self._message_texts: list[str] = []
        self._request(
            "session/prompt",
            {
                "sessionId": self.session_id,
                "prompt": [{"type": "text", "text": text}],
            },
        )
        return "".join(self._message_texts)

    def close(self) -> None:
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.process.stdin is None:
            raise ACPClientError("ACP server stdin is unavailable.")
        self.request_id += 1
        request_id = self.request_id
        self.process.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        self.process.stdin.flush()

        while True:
            message = self._read_message()
            if message.get("method") == "session/update":
                self._handle_update(message.get("params", {}))
                continue
            if message.get("method") == "session/request_permission":
                self._answer_permission(message)
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message["error"]
                raise ACPClientError(error.get("message", "ACP request failed."))
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    def _read_message(self) -> dict[str, Any]:
        if self.process.stdout is None:
            raise ACPClientError("ACP server stdout is unavailable.")
        line = self.process.stdout.readline()
        if not line:
            return_code = self.process.poll()
            raise ACPClientError(
                f"ACP server closed stdout (exit code {return_code})."
            )
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            raise ACPClientError("ACP server emitted invalid JSON.") from error
        if not isinstance(message, dict):
            raise ACPClientError("ACP server emitted a non-object JSON message.")
        return message

    def _handle_update(self, params: dict[str, Any]) -> None:
        update = params.get("update")
        if not isinstance(update, dict):
            return
        update_type = update.get("sessionUpdate")
        if update_type == "agent_message_chunk":
            content = update.get("content")
            if isinstance(content, dict) and isinstance(content.get("text"), str):
                self._message_texts.append(content["text"])
        elif update_type == "tool_call":
            print(
                f"[tool] {update.get('title', update.get('name', 'tool'))}",
                file=sys.stderr,
            )
        elif update_type == "tool_call_update" and update.get("status") in {
            "failed",
            "completed",
        }:
            print(f"[tool] {update['status']}", file=sys.stderr)

    def _answer_permission(self, request: dict[str, Any]) -> None:
        request_id = request.get("id")
        params = request.get("params", {})
        tool_call = params.get("toolCall", {}) if isinstance(params, dict) else {}
        title = tool_call.get("title", "Zapis lokalny")
        approved = False
        if sys.stdin.isatty():
            approved = (
                input(f"Agent prosi o zgodę: {title}. Zezwolić jednorazowo? [y/N] ")
                .strip()
                .casefold()
                == "y"
            )
        result = (
            {
                "outcome": {
                    "outcome": "selected",
                    "optionId": "allow-once" if approved else "reject-once",
                }
            }
            if approved
            else {"outcome": {"outcome": "selected", "optionId": "reject-once"}}
        )
        if self.process.stdin is None:
            raise ACPClientError("ACP server stdin is unavailable.")
        self.process.stdin.write(
            json.dumps(
                {"jsonrpc": "2.0", "id": request_id, "result": result}
            )
            + "\n"
        )
        self.process.stdin.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Talk to the Trinitite agent through ACP stdio."
    )
    parser.add_argument(
        "prompt",
        nargs="*",
        help="Send one prompt and exit; omit to start an interactive session.",
    )
    parser.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Working directory for the ACP session.",
    )
    args = parser.parse_args(argv)
    if not args.prompt and not sys.stdin.isatty():
        parser.error("Provide a prompt when stdin is not interactive.")

    client: LocalACPClient | None = None
    try:
        client = LocalACPClient(args.cwd)
        client.start()
        if args.prompt:
            print(client.prompt(" ".join(args.prompt)))
            return 0
        while True:
            try:
                text = input("Ty: ").strip()
            except EOFError:
                break
            if text.casefold() in {"exit", "quit"}:
                break
            if not text:
                continue
            print(f"Agent: {client.prompt(text)}")
    except (ACPClientError, OSError) as error:
        print(f"ACP client error: {error}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
