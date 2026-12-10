"""Разбор и нормализация замечаний из ответа LLM."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..core.models import SEVERITY_ORDER, Finding
from ..vcs import git
from ..vcs.diff import HUNK_HEADER, DiffSet, FileDiff

DEFAULT_EVIDENCE_TOLERANCE = 2

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE | re.IGNORECASE)
_TRAILING_COMMA = re.compile(r",\s*([\]}])")


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def normalize_path(path: str) -> str:
    cleaned = path.strip().strip('"').strip("'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def parse_findings(raw: str) -> list[Finding]:
    """Разобрать JSON-ответ модели (объект `{findings: [...]}` или массив `[...]`)."""
    payload = _extract_json(raw)
    items: list[Any] = []

    if isinstance(payload, dict):
        for key in ("findings", "issues", "comments", "results"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                items = candidate
                break
        else:
            if (payload.get("file") or payload.get("path")) and (
                payload.get("message") or payload.get("text")
            ):
                items = [payload]
    elif isinstance(payload, list):
        items = payload

    findings: list[Finding] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        file = str(item.get("file") or item.get("path") or "").strip()
        message = str(item.get("message") or item.get("text") or "").strip()
        if not file or not message:
            continue
        findings.append(
            Finding(
                file=normalize_path(file),
                line=_to_line(item.get("line")),
                severity=str(item.get("severity") or "warning"),
                category=str(item.get("category") or "logic"),
                message=message,
                suggestion=str(item.get("suggestion") or item.get("fix") or ""),
                evidence=str(
                    item.get("evidence") or item.get("quote") or item.get("snippet") or ""
                ).strip(),
            )
        )
    return sort_findings(dedupe(findings))


def dedupe(findings: list[Finding]) -> list[Finding]:
    seen: set[str] = set()
    result: list[Finding] = []
    for item in findings:
        if item.id in seen:
            continue
        seen.add(item.id)
        result.append(item)
    return result


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(
        findings,
        key=lambda item: (item.file, item.line, -SEVERITY_ORDER.get(item.severity, 0)),
    )


def filter_to_paths(findings: list[Finding], paths: list[str]) -> list[Finding]:
    """Отфильтровать галлюцинации вне diff и привести совпадения к каноническим путям."""
    canonical_by_norm: dict[str, str] = {normalize_path(p): p for p in paths}
    result: list[Finding] = []

    for item in findings:
        name = normalize_path(item.file)
        if name in canonical_by_norm:
            canonical = canonical_by_norm[name]
            result.append(item if item.file == canonical else item.with_file(canonical))
            continue

        suffix_matches = [
            canonical
            for norm, canonical in canonical_by_norm.items()
            if norm.endswith("/" + name)
        ]
        if len(suffix_matches) == 1:
            result.append(item.with_file(suffix_matches[0]))

    return result


def _parse_patch_lines(file_diff: FileDiff) -> tuple[dict[int, str], set[int]]:
    """Извлечь карту `{номер_строки: текст}` и множество изменённых строк из патча."""
    patch_lines: dict[int, str] = {}
    modified: set[int] = set(file_diff.changed_lines)
    in_hunk = False
    new_line = 0

    for line in file_diff.patch.splitlines():
        hunk = HUNK_HEADER.match(line)
        if hunk:
            in_hunk = True
            new_line = int(hunk.group("start"))
            continue
        if not in_hunk or line.startswith("\\"):
            continue
        if line.startswith("+"):
            patch_lines[new_line] = line[1:]
            modified.add(new_line)
            new_line += 1
        elif line.startswith("-"):
            modified.add(max(1, new_line))
        else:
            patch_lines[new_line] = line[1:] if line.startswith(" ") else line
            new_line += 1

    return patch_lines, modified


def _load_source_lines(root: Path, diffset: DiffSet, file_diff: FileDiff) -> list[str] | None:
    """Прочитать проверяемую версию файла для сверки номеров строк и цитат."""
    source: str | None = None
    if diffset.ref_for_content is not None:
        source = git.read_file_at_ref(root, diffset.ref_for_content, file_diff.path)
    else:
        full = root / file_diff.path
        if full.is_file():
            try:
                source = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                source = None
    return source.splitlines() if source is not None else None


def validate_evidence(
    root: Path,
    diffset: DiffSet,
    findings: list[Finding],
    *,
    tolerance: int = DEFAULT_EVIDENCE_TOLERANCE,
) -> tuple[list[Finding], int]:
    """Уровень 2 пост-валидации: проверить номер строки (±tolerance) и цитату `evidence`."""
    diff_by_path: dict[str, FileDiff] = {item.path: item for item in diffset.files}
    cache: dict[str, tuple[list[str] | None, dict[int, str], set[int]]] = {}
    kept: list[Finding] = []
    dropped = 0

    for item in findings:
        file_diff = diff_by_path.get(item.file)
        if file_diff is None:
            dropped += 1
            continue

        norm_evidence = normalize_whitespace(item.evidence)
        if item.line < 1 or not norm_evidence:
            dropped += 1
            continue

        cached = cache.get(item.file)
        if cached is None:
            patch_lines, modified = _parse_patch_lines(file_diff)
            full_lines = _load_source_lines(root, diffset, file_diff)
            cached = (full_lines, patch_lines, modified)
            cache[item.file] = cached
        full_lines, patch_lines, modified = cached

        in_full = full_lines is not None and 1 <= item.line <= len(full_lines)
        in_patch = item.line in patch_lines
        if not in_full and not in_patch:
            dropped += 1
            continue

        if not modified or not any(abs(item.line - m) <= tolerance for m in modified):
            dropped += 1
            continue

        candidates: list[str] = []
        if in_full and full_lines is not None:
            candidates.append(normalize_whitespace(full_lines[item.line - 1]))
        if in_patch:
            candidates.append(normalize_whitespace(patch_lines[item.line]))

        if any(norm_evidence in candidate for candidate in candidates):
            kept.append(item)
        else:
            dropped += 1

    return kept, dropped


def worst_severity(findings: list[Finding]) -> str | None:
    if not findings:
        return None
    return max(findings, key=lambda item: SEVERITY_ORDER.get(item.severity, 0)).severity


def worst_rank(findings: list[Finding]) -> int:
    return max((SEVERITY_ORDER.get(item.severity, 0) for item in findings), default=0)


def _to_line(value: object) -> int:
    try:
        line = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return max(0, line)


def _extract_json(raw: str) -> object:
    text = _FENCE.sub("", raw).strip()
    if not text:
        return None
    for candidate in _candidates(text):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            repaired = _TRAILING_COMMA.sub(r"\1", candidate)
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                continue
    return None


def _candidates(text: str) -> list[str]:
    result = [text]
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            result.append(text[start : end + 1])
    return result
