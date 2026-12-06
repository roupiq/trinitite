"""Loopback-only Ollama client for local chat and embedding models."""

from __future__ import annotations

import ipaddress
import json
import math
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_MODEL = "qwen3:1.7b"
DEFAULT_EMBEDDING_MODEL = "nomic-embed-text"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
NO_TOOLS_INSTRUCTION = (
    "This model cannot call tools. Do not claim to search the map, plan routes, "
    "save reports, or perform other tool actions. Answer only from the provided "
    "local passages or general knowledge, and state when a requested action "
    "cannot be performed."
)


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
        embedding_model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.model = model or os.environ.get("TRINITITE_MODEL", DEFAULT_MODEL)
        self.embedding_model = embedding_model or os.environ.get(
            "TRINITITE_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL
        )
        if not self.model.strip():
            raise LocalModelError("TRINITITE_MODEL must not be empty.")
        if not self.embedding_model.strip():
            raise LocalModelError("TRINITITE_EMBEDDING_MODEL must not be empty.")
        try:
            self.num_ctx = int(os.environ.get("TRINITITE_OLLAMA_NUM_CTX", "8192"))
            configured_timeout = float(
                timeout
                if timeout is not None
                else os.environ.get("TRINITITE_OLLAMA_TIMEOUT", "120")
            )
        except ValueError as error:
            raise LocalModelError(
                "Ollama timeout and context size must be positive numbers."
            ) from error
        if self.num_ctx < 1 or configured_timeout <= 0:
            raise LocalModelError(
                "Ollama timeout and context size must be positive numbers."
            )
        self.timeout = configured_timeout
        self.base_url = self._validate_url(
            base_url or os.environ.get("TRINITITE_OLLAMA_URL", DEFAULT_OLLAMA_URL)
        )
        self._opener = build_opener(_NoRedirect())
        self._supports_tools: bool | None = None

    @staticmethod
    def _validate_url(base_url: str) -> str:
        try:
            parsed = urlsplit(base_url)
            host = parsed.hostname
            port = parsed.port
            is_loopback = host == "localhost" or (
                host is not None and ipaddress.ip_address(host).is_loopback
            )
        except ValueError as error:
            raise LocalModelError("Ollama URL must use a loopback hostname.") from error
        if (
            parsed.scheme != "http"
            or not is_loopback
            or port is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise LocalModelError(
                "Ollama URL must use a loopback hostname and port."
            )
        return base_url.rstrip("/")

    def _request(
        self,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        data = (
            None
            if payload is None
            else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            method="GET" if data is None else "POST",
        )
        try:
            with self._opener.open(
                request, timeout=timeout if timeout is not None else self.timeout
            ) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            detail = error.read(2048).decode("utf-8", errors="replace").strip()
            raise LocalModelError(
                f"Ollama returned HTTP {error.code}: {detail or error.reason}"
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise LocalModelError(f"Could not reach local Ollama: {error}") from error
        if len(body) > MAX_RESPONSE_BYTES:
            raise LocalModelError("Ollama response exceeded the size limit.")
        try:
            result = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise LocalModelError("Ollama returned invalid JSON.") from error
        if not isinstance(result, dict):
            raise LocalModelError("Ollama returned an invalid response.")
        if isinstance(result.get("error"), str):
            raise LocalModelError(f"Ollama: {result['error']}")
        return result

    def health(self) -> dict[str, Any]:
        try:
            response = self._request("/api/tags", timeout=min(self.timeout, 2.0))
        except LocalModelError as error:
            return {
                "connected": False,
                "model_available": False,
                "chat_model_available": False,
                "embedding_model_available": False,
                "model": self.model,
                "embedding_model": self.embedding_model,
                "error": str(error),
            }
        models = response.get("models")
        if not isinstance(models, list):
            raise LocalModelError("Ollama returned an invalid model list.")
        installed = {
            entry["name"]
            for entry in models
            if isinstance(entry, dict) and isinstance(entry.get("name"), str)
        }

        def is_installed(name: str) -> bool:
            return name in installed or (
                ":" not in name and f"{name}:latest" in installed
            )

        chat_available = is_installed(self.model)
        embedding_available = is_installed(self.embedding_model)
        missing = [
            name
            for name, available in (
                (self.model, chat_available),
                (self.embedding_model, embedding_available),
            )
            if not available
        ]
        return {
            "connected": True,
            "model_available": chat_available and embedding_available,
            "chat_model_available": chat_available,
            "embedding_model_available": embedding_available,
            "model": self.model,
            "embedding_model": self.embedding_model,
            "error": (
                None
                if not missing
                else f"Model(s) not downloaded: {', '.join(missing)}. Run `make model`."
            ),
        }

    def is_available(self) -> bool:
        """Return whether the configured chat model is installed."""
        try:
            response = self._request("/api/tags", timeout=min(self.timeout, 2.0))
        except LocalModelError:
            return False
        models = response.get("models")
        if not isinstance(models, list):
            return False
        return any(
            isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and entry["name"] in {self.model, f"{self.model}:latest"}
            for entry in models
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise LocalModelError("Embedding inputs must be non-empty text.")
        response = self._request(
            "/api/embed",
            payload={"model": self.embedding_model, "input": texts},
        )
        embeddings = response.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise LocalModelError("Ollama returned an invalid embeddings list.")
        vectors: list[list[float]] = []
        for embedding in embeddings:
            if not isinstance(embedding, list) or not embedding:
                raise LocalModelError("Ollama returned an invalid embedding vector.")
            if any(isinstance(value, bool) for value in embedding):
                raise LocalModelError("Ollama returned non-numeric embeddings.")
            try:
                vector = [float(value) for value in embedding]
            except (TypeError, ValueError, OverflowError) as error:
                raise LocalModelError(
                    "Ollama returned non-numeric embeddings."
                ) from error
            if any(not math.isfinite(value) for value in vector):
                raise LocalModelError("Ollama returned invalid embedding values.")
            vectors.append(vector)
        return vectors

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        request_messages = messages
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": request_messages,
            "stream": False,
            "options": {"num_ctx": self.num_ctx},
        }
        if self.model.partition(":")[0].casefold() == "qwen3":
            payload["think"] = False
        if tools and self._supports_tools is not False:
            payload["tools"] = tools
        elif self._supports_tools is False:
            request_messages = _add_no_tools_instruction(messages)
            payload["messages"] = request_messages

        try:
            response = self._request("/api/chat", payload=payload)
        except LocalModelError as error:
            if not tools or "does not support tools" not in str(error).casefold():
                raise
            self._supports_tools = False
            request_messages = _add_no_tools_instruction(messages)
            retry_payload: dict[str, Any] = {
                "model": self.model,
                "messages": request_messages,
                "stream": False,
                "options": {"num_ctx": self.num_ctx},
            }
            if self.model.partition(":")[0].casefold() == "qwen3":
                retry_payload["think"] = False
            response = self._request(
                "/api/chat",
                payload=retry_payload,
            )
        else:
            if tools:
                self._supports_tools = True

        message = response.get("message")
        if not isinstance(message, dict):
            raise LocalModelError("Ollama returned a response without a message.")
        content = message.get("content", "")
        tool_calls = message.get("tool_calls", [])
        if not isinstance(content, str) or not isinstance(tool_calls, list):
            raise LocalModelError("Ollama returned an invalid chat message.")
        return {
            "content": content,
            "tool_calls": tool_calls,
            "tools_supported": self._supports_tools,
        }


def _add_no_tools_instruction(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = [dict(message) for message in messages]
    if result and result[0].get("role") == "system":
        content = result[0].get("content")
        if isinstance(content, str):
            result[0]["content"] = f"{content}\n\n{NO_TOOLS_INSTRUCTION}"
            return result
    result.insert(0, {"role": "system", "content": NO_TOOLS_INSTRUCTION})
    return result


OllamaChatModel = OllamaClient
