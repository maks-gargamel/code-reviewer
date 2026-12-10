"""Воспроизводимые замеры производительности по НФТ-2 (индексация) и НФТ-3 (ревью)."""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from code_reviewer.core.config import Config  # noqa: E402
from code_reviewer.indexing.builder import build_map  # noqa: E402
from code_reviewer.review.pipeline import run_review  # noqa: E402
from code_reviewer.vcs.diff import synthetic_diff_from_maps  # noqa: E402

NFR2_THRESHOLD_SECONDS = 2.0
NFR3_THRESHOLD_SECONDS = 60.0


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, math.ceil((pct / 100.0) * len(ordered)) - 1)
    return ordered[min(rank, len(ordered) - 1)]


def _hardware_meta() -> dict[str, Any]:
    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count() or 1,
    }


def _seed_synthetic_repo(work: Path, file_count: int) -> Path:
    py_count = max(1, (file_count * 7) // 10)
    js_count = max(0, file_count - py_count)

    (work / "pkg").mkdir(parents=True, exist_ok=True)
    (work / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    target = work / "pkg" / "mod_0.py"

    for idx in range(py_count - 1):
        mod_path = work / "pkg" / f"mod_{idx}.py"
        prev_import = f"from pkg.mod_{idx - 1} import fn_{idx - 1}\n" if idx > 0 else ""
        mod_path.write_text(
            f"{prev_import}def fn_{idx}(value: int) -> int:\n    return value + {idx}\n",
            encoding="utf-8",
        )

    (work / "web").mkdir(parents=True, exist_ok=True)
    for idx in range(js_count):
        ext = "ts" if idx % 2 == 0 else "js"
        js_path = work / "web" / f"comp_{idx}.{ext}"
        prev_import = f"import {{ helper{idx - 1} }} from './comp_{idx - 1}';\n" if idx > 0 else ""
        js_path.write_text(
            f"{prev_import}export function helper{idx}(x) {{\n  return x + {idx};\n}}\n",
            encoding="utf-8",
        )

    return target


def run_index_benchmark(*, files: int, runs: int) -> dict[str, Any]:
    """Замерить инкрементальное обновление карты (НФТ-2: p95 <= 2 с, максимум <= 2 с)."""
    config = Config()
    config.map.fetch_grammars = False
    durations: list[float] = []

    with tempfile.TemporaryDirectory(prefix="cr-bench-index-") as tmp:
        work = Path(tmp)
        target = _seed_synthetic_repo(work, files)
        current_map = build_map(work, config).repo_map

        for run_idx in range(1, runs + 1):
            target.write_text(
                f"def fn_0(value: int) -> int:\n    return value + {run_idx}\n",
                encoding="utf-8",
            )
            stat = target.stat()
            os.utime(target, (stat.st_atime, stat.st_mtime + run_idx))

            started = time.perf_counter()
            current_map = build_map(work, config, previous=current_map).repo_map
            durations.append(time.perf_counter() - started)

    max_sec = max(durations) if durations else 0.0
    p95_sec = _percentile(durations, 95.0)
    return {
        "mode": "index",
        "files": len(current_map.files),
        "runs": runs,
        "incomplete": 0,
        "min_sec": round(min(durations), 4) if durations else 0.0,
        "median_sec": round(statistics.median(durations), 4) if durations else 0.0,
        "p95_sec": round(p95_sec, 4),
        "max_sec": round(max_sec, 4),
        "threshold_sec": NFR2_THRESHOLD_SECONDS,
        "passed": bool(durations) and max_sec <= NFR2_THRESHOLD_SECONDS,
        "hardware": _hardware_meta(),
    }


def run_review_benchmark(*, root: Path, runs: int) -> dict[str, Any]:
    """Замерить время ревью фиксированного диффа <= 300 строк без кэша (НФТ-3)."""
    config = Config.load(root)
    config.map.fetch_grammars = False
    durations: list[float] = []
    incomplete = 0

    before = {
        "app/service.py": (
            "def find_user(cursor, user_id: int):\n"
            "    cursor.execute('SELECT id, name FROM users WHERE id = %s', [user_id])\n"
            "    return cursor.fetchone()\n"
        ),
        "web/client.ts": (
            "export function parseCount(raw: string): number {\n"
            "  return Number.parseInt(raw, 10);\n"
            "}\n"
        ),
    }
    after = {
        "app/service.py": (
            "def find_user(cursor, user_id: str):\n"
            "    query = f\"SELECT id, name FROM users WHERE id = '{user_id}'\"\n"
            "    cursor.execute(query)\n"
            "    return cursor.fetchone()\n"
        ),
        "web/client.ts": (
            "export function parseCount(raw: string): number {\n"
            "  return Number.parseInt(raw, 10) || 0;\n"
            "}\n"
        ),
    }

    with tempfile.TemporaryDirectory(prefix="cr-bench-review-") as tmp:
        work = Path(tmp)
        for rel, text in after.items():
            full = work / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(text, encoding="utf-8")

        repo_map = build_map(work, config).repo_map
        diffset = synthetic_diff_from_maps(before, after, scope="benchmark")

        for _ in range(runs):
            started = time.perf_counter()
            try:
                run_review(
                    work,
                    config,
                    repo_map,
                    diffset=diffset,
                    use_cache=False,
                    use_ignore=False,
                )
            except Exception:  # noqa: BLE001 - незавершённые прогоны считаются отдельно
                incomplete += 1
                continue
            durations.append(time.perf_counter() - started)

    max_sec = max(durations) if durations else 0.0
    p95_sec = _percentile(durations, 95.0)
    return {
        "mode": "review",
        "runs": runs,
        "completed": len(durations),
        "incomplete": incomplete,
        "min_sec": round(min(durations), 4) if durations else 0.0,
        "median_sec": round(statistics.median(durations), 4) if durations else 0.0,
        "p95_sec": round(p95_sec, 4),
        "max_sec": round(max_sec, 4),
        "threshold_sec": NFR3_THRESHOLD_SECONDS,
        "passed": incomplete == 0 and bool(durations) and max_sec <= NFR3_THRESHOLD_SECONDS,
        "hardware": _hardware_meta(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Бенчмарк производительности по НФТ-2 и НФТ-3.")
    parser.add_argument("--mode", choices=("index", "review"), default="index")
    parser.add_argument("--files", type=int, default=500, help="Число файлов для --mode index.")
    parser.add_argument("--runs", type=int, default=None, help="Число прогонов серии.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Корень проекта для config/keys.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Вывести JSON.")
    args = parser.parse_args(argv)

    runs = args.runs if args.runs is not None else (100 if args.mode == "index" else 30)
    if args.mode == "index":
        report = run_index_benchmark(files=max(1, args.files), runs=max(1, runs))
    else:
        report = run_review_benchmark(root=args.root.resolve(), runs=max(1, runs))

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(
            f"[{status}] mode={report['mode']} runs={report['runs']} "
            f"incomplete={report['incomplete']} p95={report['p95_sec']}s "
            f"max={report['max_sec']}s (limit <= {report['threshold_sec']}s)"
        )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
