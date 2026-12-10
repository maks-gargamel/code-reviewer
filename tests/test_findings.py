from __future__ import annotations

import json
from pathlib import Path

from code_reviewer.core.models import Finding, finding_id, normalize_severity
from code_reviewer.review.findings import (
    filter_to_paths,
    parse_findings,
    validate_evidence,
)
from code_reviewer.review.secrets import PLACEHOLDER
from code_reviewer.vcs.diff import DiffSet, FileDiff, synthetic_diff_from_maps


def test_parse_object_array_and_single_finding():
    obj_raw = json.dumps(
        {
            "findings": [
                {
                    "file": "src/app.py",
                    "line": 42,
                    "evidence": "return x / y",
                    "severity": "warning",
                    "category": "logic",
                    "message": "Широкое исключение",
                    "suggestion": "Сузить до ValueError",
                }
            ]
        },
        ensure_ascii=False,
    )
    parsed_obj = parse_findings(obj_raw)
    assert len(parsed_obj) == 1
    assert parsed_obj[0].evidence == "return x / y"

    arr_raw = '[{"file": "a.py", "line": 1, "quote": "x = 1", "message": "x"},]'
    parsed_arr = parse_findings(arr_raw)
    assert len(parsed_arr) == 1
    assert parsed_arr[0].evidence == "x = 1"

    single_raw = """```json
    {"file": "./app.py", "line": "7", "severity": "critical", "message": "SQLi"}
    ```"""
    single = parse_findings(single_raw)
    assert len(single) == 1
    assert single[0].file == "app.py"
    assert single[0].line == 7
    assert single[0].severity == "error"


def test_parse_garbage_and_dedupe():
    assert parse_findings("не json") == []
    dup = json.dumps(
        [
            {"file": "a.py", "line": 1, "message": "повтор"},
            {"file": "a.py", "line": 1, "message": "повтор"},
        ]
    )
    assert len(parse_findings(dup)) == 1


def test_filter_to_paths_rewrites_canonical_path_and_id_and_rejects_hallucinations():
    findings = [
        Finding(file="utils.py", line=5, severity="warning", category="logic", message="m"),
        Finding(file="ghost/app.py", line=1, severity="error", category="bug", message="fake"),
        Finding(file="other.py", line=1, severity="error", category="bug", message="missing"),
    ]
    filtered = filter_to_paths(findings, ["pkg/utils.py", "app.py"])
    assert len(filtered) == 1
    assert filtered[0].file == "pkg/utils.py"
    assert filtered[0].id == finding_id("pkg/utils.py", 5, "m")


def test_filter_to_paths_rejects_ambiguous_suffix():
    findings = [
        Finding(file="utils.py", line=1, severity="warning", category="logic", message="m")
    ]
    assert filter_to_paths(findings, ["a/utils.py", "b/utils.py"]) == []


def test_severity_aliases():
    assert normalize_severity("critical") == "error"
    assert normalize_severity("minor") == "info"
    assert normalize_severity("unknown") == "warning"


def test_validate_evidence_rejects_fabricated_lines_and_quotes(tmp_path: Path):
    before = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\n"
    after = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = eval(user_input)\n"
    (tmp_path / "app.py").write_text(after, encoding="utf-8")
    diffset = synthetic_diff_from_maps({"app.py": before}, {"app.py": after}, scope="diff")

    valid = Finding(
        file="app.py",
        line=6,
        severity="error",
        category="security",
        message="Использование eval",
        evidence="  f   =   eval(user_input) ",
    )
    nearby = Finding(
        file="app.py",
        line=4,
        severity="info",
        category="logic",
        message="Соседняя строка в допуске ±2",
        evidence="d = 4",
    )
    bad_line = Finding(
        file="app.py",
        line=999,
        severity="error",
        category="bug",
        message="Несуществующая строка",
        evidence="f = eval(user_input)",
    )
    zero_line = Finding(
        file="app.py",
        line=0,
        severity="warning",
        category="bug",
        message="Нулевая строка",
        evidence="f = eval(user_input)",
    )
    out_of_hunk = Finding(
        file="app.py",
        line=1,
        severity="warning",
        category="logic",
        message="Вне ±2 от изменённого участка",
        evidence="a = 1",
    )
    wrong_quote = Finding(
        file="app.py",
        line=6,
        severity="error",
        category="bug",
        message="Выдуманная цитата",
        evidence="nonexistent_call(x)",
    )
    empty_quote = Finding(
        file="app.py",
        line=6,
        severity="warning",
        category="logic",
        message="Пустая цитата",
        evidence="",
    )

    kept, dropped = validate_evidence(
        tmp_path,
        diffset,
        [valid, nearby, bad_line, zero_line, out_of_hunk, wrong_quote, empty_quote],
    )
    assert [item.message for item in kept] == [
        "Использование eval",
        "Соседняя строка в допуске ±2",
    ]
    assert dropped == 5


def test_validate_evidence_supports_git_ref_and_redacted_patch(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "code_reviewer.review.findings.git.read_file_at_ref",
        lambda root, ref, path: "x = 1\ntoken = 'sk-real-secret'\n" if ref == "HEAD" else None,
    )
    diffset = DiffSet(
        files=[
            FileDiff(
                path="app.py",
                patch=f"@@ -1,2 +1,2 @@\n x = 1\n-token = ''\n+token = '{PLACEHOLDER}'\n",
                changed_lines={2},
            )
        ],
        ref_for_content="HEAD",
    )
    finding = Finding(
        file="app.py",
        line=2,
        severity="error",
        category="security",
        message="Хардкод токена",
        evidence=f"token = '{PLACEHOLDER}'",
    )
    kept, dropped = validate_evidence(tmp_path, diffset, [finding])
    assert len(kept) == 1
    assert dropped == 0
