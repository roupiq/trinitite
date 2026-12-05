"""Loopback-only Ollama client for local GGUF chat models."""

from __future__ import annotations

import ipaddress
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from typing import Any


class LocalModelError(RuntimeError):
    """Raised when the configured local model cannot complete a request."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class OllamaClient:
    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        *,
        timeout: float | None = None,
    ) -> None:
        self.model = model or os.environ.get("TRINITITE_MODEL", "qwen3:1.7b")
        try:
            self.num_ctx = int(os.environ.get("TRINITITE_OLLAMA_NUM_CTX", "8192"))
        except ValueError as error:
            raise ValueError(
                "TRINITITE_OLLAMA_NUM_CTX must be a positive integer."
            ) from error
        if self.num_ctx < 1:
            raise ValueError("TRINITITE_OLLAMA_NUM_CTX must be a positive integer.")
        self.base_url = (
            base_url
            or os.environ.get("TRINITITE_OLLAMA_URL", "http://127.0.0.1:11434")
        ).rstrip("/")
        self.timeout = timeout or float(
            os.environ.get("TRINITITE_OLLAMA_TIMEOUT", "120")
        )
        self._validate_url(self.base_url)
        if not self.model.strip():
            raise ValueError("The Ollama model name must not be empty.")

    @staticmethod
    def _validate_url(base_url: str) -> None:
        try:
            parsed = urlsplit(base_url)
            host = parsed.hostname
            port = parsed.port
            is_loopback = host == "localhost" or (
                host is not None and ipaddress.ip_address(host).is_loopback
            )
        except ValueError as error:
            raise ValueError("Ollama URL must use a loopback hostname.") from error
        if (
            parsed.scheme != "http"
            or not is_loopback
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or port is None
        ):
            raise ValueError("Ollama URL must use a loopback hostname and port.")

    def _request(
        self,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="GET" if data is None else "POST",
        )
        try:
            opener = build_opener(_NoRedirect)
            with opener.open(request, timeout=timeout or self.timeout) as response:
                result = json.loads(response.read())
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise LocalModelError(
                f"Ollama returned HTTP {error.code}: {detail or error.reason}"
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise LocalModelError(f"Could not reach local Ollama: {error}") from error
        except json.JSONDecodeError as error:
            raise LocalModelError("Ollama returned invalid JSON.") from error
        if not isinstance(result, dict):
            raise LocalModelError("Ollama returned an invalid response.")
        return result

    def is_available(self) -> bool:
        try:
            response = self._request("/api/tags", timeout=2)
        except LocalModelError:
            return False
        models = response.get("models")
        if not isinstance(models, list):
            return False
        return any(
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and item["name"] in {self.model, f"{self.model}:latest"}
            for item in models
        )

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"num_ctx": self.num_ctx},
        }
        if tools:
            payload["tools"] = tools
        response = self._request("/api/chat", payload=payload)
        message = response.get("message")
        if not isinstance(message, dict):
            raise LocalModelError("Ollama returned a response without a message.")
        content = message.get("content", "")
        tool_calls = message.get("tool_calls", [])
        if not isinstance(content, str) or not isinstance(tool_calls, list):
            raise LocalModelError("Ollama returned an invalid chat message.")
        return {"content": content, "tool_calls": tool_calls}
