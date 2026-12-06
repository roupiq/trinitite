"""Client for a locally hosted Ollama chat model."""

from __future__ import annotations

import ipaddress
import json
import math
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_MODEL = "llama3.2:1b"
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
    """Raised when the local model cannot complete an agent request."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


class OllamaChatModel:
    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        *,
        embedding_model: str | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.model = model or os.environ.get("TRINITITE_MODEL", DEFAULT_MODEL)
        if not self.model.strip():
            raise LocalModelError("TRINITITE_MODEL must not be empty.")
        self.embedding_model = embedding_model or os.environ.get(
            "TRINITITE_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL
        )
        if not self.embedding_model.strip():
            raise LocalModelError("TRINITITE_EMBEDDING_MODEL must not be empty.")
        if timeout <= 0:
            raise LocalModelError("Ollama request timeout must be positive.")
        configured_url = base_url or os.environ.get(
            "TRINITITE_OLLAMA_URL", DEFAULT_OLLAMA_URL
        )
        self.base_url = self._validate_base_url(configured_url)
        self.timeout = timeout
        self._opener = build_opener(_NoRedirectHandler())
        self._supports_tools: bool | None = None

    @staticmethod
    def _validate_base_url(url: str) -> str:
        try:
            parsed = urlsplit(url)
            hostname = parsed.hostname
            parsed.port
        except ValueError as error:
            raise LocalModelError("TRINITITE_OLLAMA_URL is invalid.") from error

        is_loopback = hostname == "localhost"
        if hostname:
            try:
                is_loopback = is_loopback or ipaddress.ip_address(hostname).is_loopback
            except ValueError:
                pass
        if (
            parsed.scheme != "http"
            or not is_loopback
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise LocalModelError(
                "Ollama must use an HTTP URL on loopback, such as "
                "http://127.0.0.1:11434."
            )
        return url.rstrip("/")

    def _request_json(
        self,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        data = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
            method="POST" if data is not None else "GET",
        )
        try:
            with self._opener.open(
                request, timeout=timeout if timeout is not None else self.timeout
            ) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            detail = error.read(2048).decode("utf-8", errors="replace").strip()
            message = detail or str(error.reason)
            raise LocalModelError(
                f"Ollama returned HTTP {error.code}: {message}"
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise LocalModelError(
                f"Could not reach local Ollama at {self.base_url}: {error}"
            ) from error

        if len(body) > MAX_RESPONSE_BYTES:
            raise LocalModelError("Ollama response exceeded the size limit.")
        try:
            response_data = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise LocalModelError("Ollama returned invalid JSON.") from error
        if not isinstance(response_data, dict):
            raise LocalModelError("Ollama returned an invalid response.")
        if isinstance(response_data.get("error"), str):
            raise LocalModelError(f"Ollama: {response_data['error']}")
        return response_data

    def health(self) -> dict[str, Any]:
        try:
            response = self._request_json("/api/tags", timeout=min(self.timeout, 2.0))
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
        installed_names = {
            item["name"]
            for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }

        def is_installed(name: str) -> bool:
            return name in installed_names or (
                ":" not in name and f"{name}:latest" in installed_names
            )

        chat_model_available = is_installed(self.model)
        embedding_model_available = is_installed(self.embedding_model)
        model_available = chat_model_available and embedding_model_available
        missing_models = [
            name
            for name, available in (
                (self.model, chat_model_available),
                (self.embedding_model, embedding_model_available),
            )
            if not available
        ]
        return {
            "connected": True,
            "model_available": model_available,
            "chat_model_available": chat_model_available,
            "embedding_model_available": embedding_model_available,
            "model": self.model,
            "embedding_model": self.embedding_model,
            "error": (
                None
                if model_available
                else (
                    f"Model(s) not downloaded: {', '.join(missing_models)}. "
                    "Run `make model`."
                )
            ),
        }

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise LocalModelError("Embedding inputs must be non-empty text.")
        response = self._request_json(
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
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        request_messages = messages
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": request_messages,
            "stream": False,
        }
        if tools and self._supports_tools is not False:
            payload["tools"] = tools
        elif self._supports_tools is False:
            request_messages = _add_no_tools_instruction(messages)
            payload["messages"] = request_messages

        try:
            response = self._request_json("/api/chat", payload=payload)
        except LocalModelError as error:
            if not tools or "does not support tools" not in str(error).casefold():
                raise
            self._supports_tools = False
            request_messages = _add_no_tools_instruction(messages)
            response = self._request_json(
                "/api/chat",
                payload={
                    "model": self.model,
                    "messages": request_messages,
                    "stream": False,
                },
            )
        else:
            if tools:
                self._supports_tools = True

        message = response.get("message")
        if not isinstance(message, dict):
            raise LocalModelError("Ollama response is missing its message.")
        content = message.get("content", "")
        tool_calls = message.get("tool_calls", [])
        if not isinstance(content, str) or not isinstance(tool_calls, list):
            raise LocalModelError("Ollama returned an invalid message.")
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
