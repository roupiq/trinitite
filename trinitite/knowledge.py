"""Local text search and semantic passage retrieval."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit

from pypdf import PdfReader

from trinitite.local_model import LocalModelError

MIN_SEMANTIC_SIMILARITY = 0.2
DEFAULT_PASSAGE_SIZE = 600
DEFAULT_PASSAGE_OVERLAP = 120


class _VisibleTextParser(HTMLParser):
    _HIDDEN_TAGS = {"footer", "head", "header", "nav", "script", "style"}
    _VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self, *, article_only: bool = False) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.headings: list[str] = []
        self._hidden_stack: list[str] = []
        self._heading_tag: str | None = None
        self._heading_parts: list[str] = []
        self._article_only = article_only
        self._article_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._article_only:
            if tag == "article":
                self._article_depth += 1
                self.parts.append("\n")
                return
            if self._article_depth == 0:
                return
        if self._hidden_stack:
            if tag not in self._VOID_TAGS:
                self._hidden_stack.append(tag)
            return
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if (
            tag in self._HIDDEN_TAGS
            or attributes.get("id") == "pageMetadata"
            or attributes.get("aria-hidden") == "true"
            or "hide" in classes
        ):
            if tag not in self._VOID_TAGS:
                self._hidden_stack.append(tag)
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._heading_tag = tag
            self._heading_parts = []
        if tag in {"article", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._article_only:
            if tag == "article" and self._article_depth:
                self._article_depth -= 1
                return
            if self._article_depth == 0:
                return
        if self._hidden_stack:
            if tag in self._hidden_stack:
                while self._hidden_stack:
                    hidden_tag = self._hidden_stack.pop()
                    if hidden_tag == tag:
                        break
            return
        if tag == self._heading_tag:
            heading = " ".join(" ".join(self._heading_parts).split())
            if heading:
                self.headings.append(heading)
            self._heading_tag = None
            self._heading_parts = []
        if tag in {"article", "li", "p"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if (
            not self._hidden_stack
            and (not self._article_only or self._article_depth > 0)
        ):
            self.parts.append(data)
            if self._heading_tag is not None:
                self._heading_parts.append(data)


_STOPWORDS = {
    "a",
    "ale",
    "albo",
    "co",
    "czy",
    "dla",
    "do",
    "i",
    "jak",
    "jest",
    "krótko",
    "na",
    "o",
    "oraz",
    "podaj",
    "podczas",
    "po",
    "proszę",
    "się",
    "w",
    "z",
    "że",
    "answer",
    "briefly",
    "explain",
    "odpowiedz",
    "please",
    "podstawie",
    "tell",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "źródłach",
}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)


@dataclass(frozen=True)
class SearchResult:
    text: str
    source: str
    section: str
    source_url: str | None = None


EmbeddingFunction = Callable[[list[str]], list[list[float]]]


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise LocalModelError("Embedding vectors have different dimensions.")
    if any(not math.isfinite(value) for value in left + right):
        raise LocalModelError("Embedding model returned invalid vector values.")
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


class LocalKnowledgeBase:
    SUPPORTED_SUFFIXES = {".txt", ".md", ".html", ".htm", ".pdf"}

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._embedding_cache: dict[str, list[float]] = {}
        self._embedding_lock = RLock()

    @staticmethod
    def _read_document(path: Path) -> tuple[str, str]:
        section = path.stem
        if path.suffix.lower() == ".pdf":
            reader = PdfReader(path)
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.lower() in {".html", ".htm"}:
            parser = _VisibleTextParser(article_only="<article" in text.casefold())
            parser.feed(text)
            text = " ".join(parser.parts)
            if parser.headings:
                section = parser.headings[0]
        return " ".join(text.split()), section

    @staticmethod
    def source_url(path: Path) -> str | None:
        metadata_path = path.with_suffix(".json")
        if not metadata_path.is_file():
            return None
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            url = metadata.get("url") if isinstance(metadata, dict) else None
            parts = urlsplit(url) if isinstance(url, str) else None
            port = parts.port if parts is not None else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return None
        hostname = (parts.hostname or "").lower() if parts is not None else ""
        if (
            parts is None
            or parts.scheme != "https"
            or not (hostname == "gov.pl" or hostname.endswith(".gov.pl"))
            or parts.username is not None
            or parts.password is not None
            or port not in (None, 443)
        ):
            return None
        return url

    def passages(
        self,
        *,
        max_chars: int = DEFAULT_PASSAGE_SIZE,
        overlap: int = DEFAULT_PASSAGE_OVERLAP,
    ) -> list[SearchResult]:
        """Split local documents into overlapping passages for semantic retrieval."""
        if max_chars < 1 or overlap < 0 or overlap >= max_chars:
            raise ValueError("Passage size must be positive and overlap smaller than size.")
        if not self.directory.exists():
            return []

        passages: list[SearchResult] = []
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SUPPORTED_SUFFIXES:
                continue
            text, section = self._read_document(path)
            source_url = self.source_url(path)
            start = 0
            while start < len(text):
                end = min(start + max_chars, len(text))
                if end < len(text):
                    boundary = text.rfind(" ", start + max_chars // 2, end)
                    if boundary > start:
                        end = boundary
                passage = text[start:end].strip()
                if passage:
                    passages.append(
                        SearchResult(
                            text=passage,
                            source=str(path),
                            section=section,
                            source_url=source_url,
                        )
                    )
                if end >= len(text):
                    break
                start = max(start + 1, end - overlap)
                while start < len(text) and text[start].isspace():
                    start += 1
        return passages

    def search_semantic(
        self,
        query: str,
        embed: EmbeddingFunction,
        *,
        limit: int = 5,
    ) -> list[SearchResult]:
        """Return the nearest local passages using cosine similarity."""
        if not query.strip() or limit < 1:
            return []
        passages = self.passages()
        if not passages:
            return []

        with self._embedding_lock:
            current_texts = {passage.text for passage in passages}
            self._embedding_cache = {
                text: vector
                for text, vector in self._embedding_cache.items()
                if text in current_texts
            }
            missing_texts = sorted(current_texts - self._embedding_cache.keys())
            for offset in range(0, len(missing_texts), 32):
                batch = missing_texts[offset : offset + 32]
                embeddings = embed(batch)
                if len(embeddings) != len(batch):
                    raise LocalModelError("Embedding model returned an incomplete batch.")
                self._embedding_cache.update(zip(batch, embeddings))

            query_embeddings = embed([query])
            if len(query_embeddings) != 1:
                raise LocalModelError("Embedding model returned an invalid query vector.")
            query_embedding = query_embeddings[0]
            ranked = [
                (
                    _cosine_similarity(
                        query_embedding, self._embedding_cache[passage.text]
                    ),
                    passage,
                )
                for passage in passages
            ]

        ranked.sort(key=lambda item: (-item[0], item[1].source, item[1].text))
        results: list[SearchResult] = []
        seen_sources: set[str] = set()
        for similarity, passage in ranked:
            if similarity < MIN_SEMANTIC_SIMILARITY:
                break
            if passage.source in seen_sources:
                continue
            results.append(passage)
            seen_sources.add(passage.source)
            if len(results) == limit:
                break
        return results

    def search(self, query: str, *, limit: int = 5) -> list[SearchResult]:
        terms = {
            term
            for term in _tokens(query)
            if len(term) > 2 and term not in _STOPWORDS
        }
        if not terms:
            return []

        results: list[tuple[int, SearchResult]] = []
        if not self.directory.exists():
            return []
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SUPPORTED_SUFFIXES:
                continue
            normalized, section = self._read_document(path)
            body_tokens = Counter(_tokens(normalized))
            heading_tokens = set(_tokens(section))
            score = sum(
                min(body_tokens[term], 6) + (5 if term in heading_tokens else 0)
                for term in terms
            )
            if score:
                folded = normalized.casefold()
                first_match = min(
                    (folded.find(term) for term in terms if folded.find(term) >= 0),
                    default=0,
                )
                start = max(0, first_match - 300)
                results.append(
                    (
                        score,
                        SearchResult(
                            text=normalized[start : start + DEFAULT_PASSAGE_SIZE],
                            source=str(path),
                            section=section,
                            source_url=self.source_url(path),
                        ),
                    )
                )
        results.sort(key=lambda item: (-item[0], item[1].source))
        return [result for _, result in results[:limit]]
