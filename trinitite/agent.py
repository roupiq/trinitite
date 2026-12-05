"""Deterministic agent stub; connect ACP and a local model in the next iteration."""

from __future__ import annotations

from trinitite.knowledge import LocalKnowledgeBase


class CrisisAgent:
    def __init__(self, knowledge: LocalKnowledgeBase) -> None:
        self.knowledge = knowledge

    def ask(self, query: str) -> str:
        results = self.knowledge.search(query)
        if not results:
            return "Nie znaleziono pasujących informacji w lokalnych źródłach."
        lines = [
            "To deterministyczny prototyp wyszukiwania, nie porada wygenerowana przez AI."
        ]
        for result in results:
            lines.append(f"\nŹródło: {result.source} (sekcja: {result.section})")
            lines.append(result.text)
        return "\n".join(lines)
