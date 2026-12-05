"""Simple local text search placeholder; replace with indexed RAG as needed."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path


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


class LocalKnowledgeBase:
    SUPPORTED_SUFFIXES = {".txt", ".md", ".html", ".htm"}

    def __init__(self, directory: Path) -> None:
        self.directory = directory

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
            text = path.read_text(encoding="utf-8", errors="replace")
            section = path.stem
            if path.suffix.lower() in {".html", ".htm"}:
                parser = _VisibleTextParser(
                    article_only="<article" in text.casefold()
                )
                parser.feed(text)
                text = " ".join(parser.parts)
                if parser.headings:
                    section = parser.headings[0]
            normalized = " ".join(text.split())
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
                            text=normalized[start : start + 1200],
                            source=str(path),
                            section=section,
                        ),
                    )
                )
        results.sort(key=lambda item: (-item[0], item[1].source))
        return [result for _, result in results[:limit]]
