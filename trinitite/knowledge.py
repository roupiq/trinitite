"""Local text search and semantic passage retrieval."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
from array import array
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock
from urllib.parse import urljoin, urlsplit

from pypdf import PdfReader
from pypdf.errors import DependencyError, PdfReadError

from trinitite.govpl import validate_source_url
from trinitite.local_model import LocalModelError
from trinitite.settings import rag_settings

LOGGER = logging.getLogger(__name__)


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
        self.title_parts: list[str] = []
        self._hidden_stack: list[str] = []
        self._heading_tag: str | None = None
        self._heading_parts: list[str] = []
        self._inside_title = False
        self._title_seen = False
        self._article_only = article_only
        self._article_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and not self._title_seen:
            self._inside_title = True
            self._title_seen = True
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
        if tag == "title":
            self._inside_title = False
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
        if self._inside_title:
            self.title_parts.append(data)
        if (
            not self._hidden_stack
            and (not self._article_only or self._article_depth > 0)
        ):
            self.parts.append(data)
            if self._heading_tag is not None:
                self._heading_parts.append(data)


class _LinkedDocumentTitleParser(HTMLParser):
    def __init__(self, base_url: str, target_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.target_url = urlsplit(target_url)
        self.title = ""
        self._inside_link = False
        self._link_title = ""
        self._link_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "a":
            href = attributes.get("href")
            if not href:
                return
            linked_url = urlsplit(urljoin(self.base_url, href))
            if (
                linked_url.scheme.lower() == self.target_url.scheme.lower()
                and linked_url.netloc.lower() == self.target_url.netloc.lower()
                and linked_url.path.rstrip("/") == self.target_url.path.rstrip("/")
                and linked_url.query == self.target_url.query
            ):
                self._inside_link = True
                self._link_title = attributes.get("title") or ""
                self._link_parts = []
        elif tag == "img" and self._inside_link:
            alt = attributes.get("alt")
            if alt:
                self._link_parts.append(alt)

    def handle_data(self, data: str) -> None:
        if self._inside_link:
            self._link_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._inside_link:
            self.title = _clean_title(
                self._link_title or " ".join(self._link_parts)
            )
            self._inside_link = False


def _clean_title(value: str) -> str:
    title = " ".join(value.split())
    title = re.sub(
        r"\s*(?:\||–|—|-)\s*(?:Portal\s+)?Gov\.pl\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"\s*(?:\||–|—|-)\s*Poradnik\s+bezpieczeństwa\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    )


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
    title: str | None = None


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


def _passage_terms(query: str) -> set[str]:
    terms = set()
    for token in re.findall(r"[^\W_]+", query, flags=re.UNICODE):
        normalized = token.casefold()
        if token.isupper() and len(normalized) > 1:
            terms.add(normalized)
        elif len(normalized) > 2 and normalized not in _STOPWORDS:
            terms.add(normalized)
    return terms


def _semantic_candidates(
    passages: list[SearchResult], query: str, candidate_count: int
) -> list[SearchResult]:
    if len(passages) <= candidate_count:
        return passages

    terms = _passage_terms(query)
    if not terms:
        return []

    ranked: list[tuple[int, SearchResult]] = []
    for passage in passages:
        body_tokens = Counter(_tokens(passage.text))
        body_prefixes = Counter(
            token[:5] for token in body_tokens if len(token) >= 5
        )
        heading = _tokens(f"{passage.section} {passage.title or ''}")
        heading_terms = set(heading)
        heading_prefixes = {token[:5] for token in heading if len(token) >= 5}
        score = 0
        for term in terms:
            count = body_tokens[term]
            if not count and len(term) >= 5:
                count = body_prefixes[term[:5]]
            score += min(count, 6)
            if term in heading_terms or (
                len(term) >= 5 and term[:5] in heading_prefixes
            ):
                score += 5
        if score:
            ranked.append((score, passage))

    ranked.sort(key=lambda item: (-item[0], item[1].source, item[1].text))
    return [passage for _, passage in ranked[:candidate_count]]


class LocalKnowledgeBase:
    SUPPORTED_SUFFIXES = {".txt", ".md", ".html", ".htm", ".pdf"}

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._embedding_cache: dict[tuple[str, str], list[float]] = {}
        self._embedding_lock = RLock()
        self._document_cache: dict[
            str, tuple[tuple[int, int, int, int], tuple[str, str, str]]
        ] = {}
        self._document_cache_lock = RLock()

    @property
    def _embedding_cache_path(self) -> Path:
        return self.directory / ".trinitite-rag" / "embeddings.sqlite3"

    @staticmethod
    def _document_signature(path: Path) -> tuple[int, int, int, int]:
        source_stat = path.stat()
        metadata_path = path.with_suffix(".json")
        try:
            metadata_stat = metadata_path.stat()
        except FileNotFoundError:
            metadata_size = 0
            metadata_mtime_ns = 0
        else:
            metadata_size = metadata_stat.st_size
            metadata_mtime_ns = metadata_stat.st_mtime_ns
        return (
            source_stat.st_size,
            source_stat.st_mtime_ns,
            metadata_size,
            metadata_mtime_ns,
        )

    def _read_document_cached(self, path: Path) -> tuple[str, str, str]:
        relative_path = path.relative_to(self.directory).as_posix()
        signature = self._document_signature(path)
        with self._document_cache_lock:
            cached = self._document_cache.get(relative_path)
            if cached and cached[0] == signature:
                return cached[1]

            cache_path = self._embedding_cache_path
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(cache_path)
            try:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS documents ("
                    "path TEXT PRIMARY KEY, "
                    "source_size INTEGER NOT NULL, "
                    "source_mtime_ns INTEGER NOT NULL, "
                    "metadata_size INTEGER NOT NULL, "
                    "metadata_mtime_ns INTEGER NOT NULL, "
                    "text TEXT NOT NULL, "
                    "section TEXT NOT NULL, "
                    "title TEXT NOT NULL"
                    ") WITHOUT ROWID"
                )
                row = connection.execute(
                    "SELECT source_size, source_mtime_ns, metadata_size, "
                    "metadata_mtime_ns, text, section, title "
                    "FROM documents WHERE path = ?",
                    (relative_path,),
                ).fetchone()
                if row and tuple(row[:4]) == signature:
                    document = (row[4], row[5], row[6])
                else:
                    document = self._read_document(path)
                    connection.execute(
                        "INSERT OR REPLACE INTO documents "
                        "(path, source_size, source_mtime_ns, metadata_size, "
                        "metadata_mtime_ns, text, section, title) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (relative_path, *signature, *document),
                    )
                    connection.commit()
            finally:
                connection.close()

            self._document_cache[relative_path] = (signature, document)
            return document

    @staticmethod
    def _ensure_embeddings_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS embeddings ("
            "embedding_model TEXT NOT NULL, "
            "passage_hash TEXT NOT NULL, "
            "vector BLOB NOT NULL, "
            "PRIMARY KEY (embedding_model, passage_hash)"
            ") WITHOUT ROWID"
        )

    def _load_persisted_embeddings(
        self, texts: list[str], embedding_model_id: str
    ) -> dict[str, list[float]]:
        cache_path = self._embedding_cache_path
        if not cache_path.is_file():
            return {}

        text_by_hash = {
            hashlib.sha256(text.encode("utf-8")).hexdigest(): text for text in texts
        }
        loaded: dict[str, list[float]] = {}
        connection = sqlite3.connect(cache_path)
        try:
            self._ensure_embeddings_table(connection)
            hashes = list(text_by_hash)
            for offset in range(0, len(hashes), 500):
                batch = hashes[offset : offset + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = connection.execute(
                    "SELECT passage_hash, vector FROM embeddings "
                    f"WHERE embedding_model = ? AND passage_hash IN ({placeholders})",
                    [embedding_model_id, *batch],
                )
                for passage_hash, vector_blob in rows:
                    vector = array("f")
                    try:
                        vector.frombytes(vector_blob)
                    except (TypeError, ValueError) as error:
                        raise LocalModelError(
                            "Persisted RAG embedding is invalid."
                        ) from error
                    if not vector or any(not math.isfinite(value) for value in vector):
                        raise LocalModelError(
                            "Persisted RAG embedding contains invalid values."
                        )
                    loaded[text_by_hash[passage_hash]] = vector.tolist()
        finally:
            connection.close()
        return loaded

    def _store_persisted_embeddings(
        self,
        texts: list[str],
        embeddings: list[list[float]],
        embedding_model_id: str,
    ) -> None:
        cache_path = self._embedding_cache_path
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(cache_path)
        try:
            self._ensure_embeddings_table(connection)
            vectors = []
            for text, embedding in zip(texts, embeddings):
                vector = array("f", embedding)
                vectors.append(
                    (
                        embedding_model_id,
                        hashlib.sha256(text.encode("utf-8")).hexdigest(),
                        vector.tobytes(),
                    )
                )
            connection.executemany(
                "INSERT OR REPLACE INTO embeddings "
                "(embedding_model, passage_hash, vector) VALUES (?, ?, ?)",
                vectors,
            )
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _source_metadata(path: Path) -> dict[str, object]:
        metadata_path = path.with_suffix(".json")
        if not metadata_path.is_file():
            return {}
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return metadata if isinstance(metadata, dict) else {}

    @staticmethod
    def _fallback_title(path: Path, source_url: str | None) -> str:
        if source_url:
            slug = Path(urlsplit(source_url).path).name
            if slug and slug != "attachment" and not re.fullmatch(r"[0-9a-f-]{16,}", slug):
                return _clean_title(re.sub(r"[-_]+", " ", slug).title())
        if re.fullmatch(r"[0-9a-f]{16}", path.stem):
            return "Dokument PDF" if path.suffix.lower() == ".pdf" else "Źródło gov.pl"
        return _clean_title(path.stem.replace("-", " ").replace("_", " "))

    @staticmethod
    def _linked_document_title(directory: Path, source_url: str | None) -> str:
        if not source_url:
            return ""
        for html_path in sorted(directory.glob("*.html")):
            page_url = LocalKnowledgeBase.source_url(html_path)
            if not page_url:
                continue
            parser = _LinkedDocumentTitleParser(page_url, source_url)
            parser.feed(html_path.read_text(encoding="utf-8", errors="replace"))
            if parser.title:
                return parser.title
        return ""

    @staticmethod
    def _read_document(path: Path) -> tuple[str, str, str]:
        metadata = LocalKnowledgeBase._source_metadata(path)
        metadata_title = metadata.get("title")
        title = _clean_title(metadata_title) if isinstance(metadata_title, str) else ""
        source_url = LocalKnowledgeBase.source_url(path)
        section = ""
        if path.suffix.lower() == ".pdf":
            try:
                reader = PdfReader(path)
                text = "\n".join(
                    page.extract_text() or "" for page in reader.pages
                )
                pdf_metadata = reader.metadata
                if not title and pdf_metadata and pdf_metadata.title:
                    title = _clean_title(str(pdf_metadata.title))
                if not title:
                    title = LocalKnowledgeBase._linked_document_title(
                        path.parent, source_url
                    )
            except (DependencyError, OSError, PdfReadError) as error:
                LOGGER.warning("Skipping unreadable PDF %s: %s", path, error)
                title = title or LocalKnowledgeBase._fallback_title(path, source_url)
                return "", title, title
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.lower() in {".html", ".htm"}:
            parser = _VisibleTextParser(article_only="<article" in text.casefold())
            parser.feed(text)
            text = " ".join(parser.parts)
            if parser.headings:
                section = _clean_title(parser.headings[0])
            if not title:
                title = _clean_title(" ".join(parser.title_parts))
            if not title and section:
                title = section

        if not title:
            title = LocalKnowledgeBase._fallback_title(path, source_url)
        if not section:
            section = title if re.fullmatch(r"[0-9a-f]{16}", path.stem) else path.stem
        return " ".join(text.split()), section, title

    @staticmethod
    def source_url(path: Path) -> str | None:
        try:
            metadata = LocalKnowledgeBase._source_metadata(path)
            url = metadata.get("url")
            if not isinstance(url, str):
                return None
            validate_source_url(url)
        except ValueError:
            return None
        return url

    def passages(
        self,
        *,
        max_chars: int | None = None,
        overlap: int | None = None,
    ) -> list[SearchResult]:
        """Split local documents into overlapping passages for semantic retrieval."""
        if max_chars is None or overlap is None:
            settings = rag_settings()
            max_chars = settings.chunk_size if max_chars is None else max_chars
            overlap = settings.chunk_overlap if overlap is None else overlap
        if max_chars < 1 or overlap < 0 or overlap >= max_chars:
            raise ValueError("Passage size must be positive and overlap smaller than size.")
        if not self.directory.exists():
            return []

        passages: list[SearchResult] = []
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SUPPORTED_SUFFIXES:
                continue
            text, section, title = self._read_document_cached(path)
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
                            title=title,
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
        limit: int | None = None,
        embedding_model_id: str | None = None,
    ) -> list[SearchResult]:
        """Return the nearest local passages using cosine similarity."""
        if not query.strip() or (limit is not None and limit < 1):
            return []
        settings = rag_settings()
        result_limit = settings.max_results if limit is None else limit
        passages = self.passages(
            max_chars=settings.chunk_size,
            overlap=settings.chunk_overlap,
        )
        if not passages:
            return []
        passages = _semantic_candidates(
            passages, query, settings.candidate_count
        )
        if not passages:
            return []

        with self._embedding_lock:
            current_texts = sorted({passage.text for passage in passages})
            model_key = embedding_model_id or ""
            cache_keys = {(model_key, text) for text in current_texts}
            self._embedding_cache = {
                key: vector
                for key, vector in self._embedding_cache.items()
                if key in cache_keys
            }
            if embedding_model_id:
                persisted = self._load_persisted_embeddings(
                    current_texts, embedding_model_id
                )
                self._embedding_cache.update(
                    ((model_key, text), vector)
                    for text, vector in persisted.items()
                )
            missing_texts = [
                text
                for text in current_texts
                if (model_key, text) not in self._embedding_cache
            ]
            for offset in range(0, len(missing_texts), settings.embedding_batch_size):
                batch = missing_texts[
                    offset : offset + settings.embedding_batch_size
                ]
                embeddings = embed(batch)
                if len(embeddings) != len(batch):
                    raise LocalModelError("Embedding model returned an incomplete batch.")
                self._embedding_cache.update(
                    ((model_key, text), vector)
                    for text, vector in zip(batch, embeddings)
                )
                if embedding_model_id:
                    self._store_persisted_embeddings(
                        batch, embeddings, embedding_model_id
                    )

            query_embeddings = embed([query])
            if len(query_embeddings) != 1:
                raise LocalModelError("Embedding model returned an invalid query vector.")
            query_embedding = query_embeddings[0]
            ranked = [
                (
                    _cosine_similarity(
                        query_embedding,
                        self._embedding_cache[(model_key, passage.text)],
                    ),
                    passage,
                )
                for passage in passages
            ]

        ranked.sort(key=lambda item: (-item[0], item[1].source, item[1].text))
        results: list[SearchResult] = []
        seen_sources: set[str] = set()
        for similarity, passage in ranked:
            if similarity < settings.min_similarity:
                break
            if passage.source in seen_sources:
                continue
            results.append(passage)
            seen_sources.add(passage.source)
            if len(results) == result_limit:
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
        chunk_size = rag_settings().chunk_size
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in self.SUPPORTED_SUFFIXES:
                continue
            normalized, section, title = self._read_document_cached(path)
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
                            text=normalized[start : start + chunk_size],
                            source=str(path),
                            section=section,
                            source_url=self.source_url(path),
                            title=title,
                        ),
                    )
                )
        results.sort(key=lambda item: (-item[0], item[1].source))
        return [result for _, result in results[:limit]]
