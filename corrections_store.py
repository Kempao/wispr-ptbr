from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


DEFAULT_VOCABULARY = [
    "Windows",
    "Ctrl+Win",
    "Windows Search",
    "Explorer",
    "OpenAI",
    "Whisper",
    "Wispr",
    "ChatGPT",
    "PT-BR",
    "AM Engenharia",
]

DEFAULT_REPLACEMENTS = [
    {"from": "Indos", "to": "Windows"},
]


def default_corrections_data() -> dict[str, Any]:
    return {
        "version": 1,
        "vocabulary": list(DEFAULT_VOCABULARY),
        "replacements": [dict(item) for item in DEFAULT_REPLACEMENTS],
    }


def _clean_text(value: str) -> str:
    return " ".join(str(value or "").strip().split())


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        clean = _clean_text(item)
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def _term_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)


def apply_text_corrections(text: str, data: dict[str, Any] | None) -> str:
    corrected = str(text or "")
    data = data or {}

    replacements = data.get("replacements") or []
    normalized_replacements: list[tuple[str, str]] = []
    for item in replacements:
        if isinstance(item, dict):
            src = _clean_text(item.get("from", ""))
            dst = _clean_text(item.get("to", ""))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            src = _clean_text(item[0])
            dst = _clean_text(item[1])
        else:
            continue
        if src and dst:
            normalized_replacements.append((src, dst))

    for src, dst in sorted(normalized_replacements, key=lambda pair: len(pair[0]), reverse=True):
        corrected = _term_pattern(src).sub(dst, corrected)

    vocabulary = _dedupe_preserve_order([str(item) for item in (data.get("vocabulary") or [])])
    for term in sorted(vocabulary, key=len, reverse=True):
        corrected = _term_pattern(term).sub(term, corrected)

    return corrected


def build_prompt_addendum(data: dict[str, Any] | None, *, max_items: int = 80) -> str:
    data = data or {}
    vocabulary = _dedupe_preserve_order([str(item) for item in (data.get("vocabulary") or [])])[:max_items]
    replacements = []
    for item in (data.get("replacements") or [])[:max_items]:
        if isinstance(item, dict):
            src = _clean_text(item.get("from", ""))
            dst = _clean_text(item.get("to", ""))
            if src and dst:
                replacements.append(f"{src} -> {dst}")
    parts = []
    if vocabulary:
        parts.append("Use exatamente esta grafia quando estes termos forem falados: " + ", ".join(vocabulary) + ".")
    if replacements:
        parts.append("Correções conhecidas de transcrição: " + "; ".join(replacements) + ".")
    return " ".join(parts)


class CorrectionStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return default_corrections_data()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        data = default_corrections_data()
        if isinstance(raw, dict):
            if isinstance(raw.get("vocabulary"), list):
                data["vocabulary"] = _dedupe_preserve_order([str(item) for item in raw["vocabulary"]])
            if isinstance(raw.get("replacements"), list):
                items = []
                for item in raw["replacements"]:
                    if not isinstance(item, dict):
                        continue
                    src = _clean_text(item.get("from", ""))
                    dst = _clean_text(item.get("to", ""))
                    if src and dst:
                        items.append({"from": src, "to": dst})
                data["replacements"] = items
        return data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(self.path)

    def add_vocabulary(self, term: str) -> None:
        terms = list(self.data.get("vocabulary") or [])
        terms.append(_clean_text(term))
        self.data["vocabulary"] = _dedupe_preserve_order(terms)
        self.save()

    def remove_vocabulary(self, term: str) -> None:
        key = _clean_text(term).casefold()
        self.data["vocabulary"] = [item for item in self.data.get("vocabulary", []) if str(item).casefold() != key]
        self.save()

    def add_replacement(self, source: str, target: str) -> None:
        src = _clean_text(source)
        dst = _clean_text(target)
        if not src or not dst:
            return
        items = [item for item in self.data.get("replacements", []) if str(item.get("from", "")).casefold() != src.casefold()]
        items.append({"from": src, "to": dst})
        self.data["replacements"] = items
        self.save()

    def remove_replacement(self, source: str) -> None:
        key = _clean_text(source).casefold()
        self.data["replacements"] = [item for item in self.data.get("replacements", []) if str(item.get("from", "")).casefold() != key]
        self.save()

    def apply(self, text: str) -> str:
        return apply_text_corrections(text, self.data)

    def prompt_addendum(self) -> str:
        return build_prompt_addendum(self.data)
