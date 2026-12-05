"""Simple local text search placeholder; replace with indexed RAG as needed."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._hidden_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._hidden_depth:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self.parts.append(data)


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
        terms = {term.casefold() for term in query.split() if term}
        if not terms:
            return []

        results: list[tuple[int, SearchResult]] = []
        if not self.directory.exists():
            return []
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SUPPORTED_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.suffix.lower() in {".html", ".htm"}:
                parser = _VisibleTextParser()
                parser.feed(text)
                text = " ".join(parser.parts)
            normalized = " ".join(text.split())
            folded = normalized.casefold()
            score = sum(folded.count(term) for term in terms)
            if score:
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
                            section=path.stem,
                        ),
                    )
                )
        results.sort(key=lambda item: (-item[0], item[1].source))
        return [result for _, result in results[:limit]]
