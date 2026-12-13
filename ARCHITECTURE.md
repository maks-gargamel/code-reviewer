# Архитектура `code-reviewer`

Документ описывает слоистую архитектуру `code-reviewer` (`>= Python 3.12`), потоки данных, формат хранения и ключевые инженерные решения.

## Слои и зависимости

```text
cli/ (Typer-команды: init, status, map, check, keys, models, demo, doctor)
  ├── workflows/ (demo, eval, doctor)
  ├── review/    (pipeline, scan [--all], diff context, chunking, prompt, secrets, findings, ignore, history)
  ├── indexing/  (discovery, parsers [ast/treesitter+ts_ast/plain], resolver, builder, graph)
  ├── render/    (rich console + spinner, report table/json/md, views)
  ├── llm/       (protocol, thread-safe KeyPool, управление keys.txt, local_models [Ollama], OpenAICompatClient на httpx)
  ├── vcs/       (git CLI wrapper, diff parser/collector, pre-commit hook с поддержкой frozen-бинарника)
  └── core/      (models [MAP_VERSION=2], config [pydantic], errors, patterns, atomic storage)
```

- Зависимости направлены строго сверху вниз к `core/`.
- Модули `cli/` не содержат бизнес-логики: они разбирают аргументы, вызывают функции из `indexing/`, `review/` или `workflows/` и передают результат в `render/`.
- Все ошибки доменного уровня наследуются от `AppError` (`core/errors.py`) и перехватываются на границе CLI для аккуратного вывода без трейсбеков.

## Потоки данных

### Проход 1: индексация репозитория (`init`)

```mermaid
flowchart LR
    A["git ls-files / os.walk"] --> B["indexing/discovery.py"]
    B --> C{"Выбор адаптера"}
    C -->|".py / .pyi / .pyw"| D["PythonAdapter (ast)"]
    C -->|"JS / TS / TSX (Tier B)"| E["TreeSitterAdapter + ts_ast.py"]
    C -->|"Прочее / fallback"| F["PlainAdapter"]
    D & E & F --> G["Символы, сигнатуры, импорты"]
    G --> H["indexing/resolver.py (Python, JS/TS)"]
    H --> I["RepoMap (MAP_VERSION=2) + граф зависимостей"]
    I --> J[".code-reviewer/map.json + state.json"]
```

### Проход 2: ревью изменений (`check` и `check --all`)

```mermaid
flowchart LR
    A["vcs/diff.py или review/scan.py (--all)"] --> B["review/secrets.py (redact)"]
    B --> C["review/chunking.py (plan_chunks)"]
    D["RepoMap (O(1) индексы)"] --> E["review/context.py"]
    C & E --> F["review/prompt.py"]
    F --> G{"ResponseCache?"}
    G -->|"Hit"| I["review/findings.py"]
    G -->|"Miss"| H["llm/client.py + KeyPool / Ollama fallback"]
    H --> I
    I --> J["filter_to_paths -> validate_evidence -> ignore"]
    J --> K["render/* (table/json/md)"]
```

## Форматы хранения в `.code-reviewer/`

| Путь | Назначение |
|---|---|
| `config.toml` | Настройки проекта (валидируются Pydantic, объединяются с `~/.config/code-reviewer/config.toml`) |
| `map.json` | Снимок `RepoMap`: файлы, сигнатуры, docstring, рёбра графа (`internal` / `external` / `unresolved`) |
| `state.json` | Метаданные: `last_map_at`, `last_map_head`, `last_reviewed_commit`, `last_check_at`, `branch`, `remote_warned` |
| `cache/*.json` | Кэш ответов LLM по `sha256(model, system, user)` |
| `keys.txt` | Список API-ключей (по одному на строку, права `0600`, управляется через `keys`, в `.gitignore`) |

Локальные модели Ollama хранятся в глобальном реестре `~/.config/code-reviewer/local-models.json` (управляется через `models`).

## Ключевые архитектурные решения и компоненты

1. **Индексированный `RepoMap` (`MAP_VERSION = 2`):** ленивые индексы входящих/исходящих/внешних рёбер (`O(1)` lookup вместо линейного сканирования на каждом шаге BFS).
2. **Потокобезопасный `KeyPool` и автопереход на Ollama (`keys`, `models`, `FallbackLLMClient`):** параллельные чанки разделяют один пул ключей под `threading.Lock`; `keys add/list/remove/clear` обеспечивают скрытый ввод, права `0600` и маскированный вывод; при отсутствии или исчерпании ключей `FallbackLLMClient` автоматически переключается на активную локальную модель Ollama.
3. **AST-дополнение поверх `tree-sitter` (`ts_ast.py`) и `resolver.py` для JS/TS/TSX:** поверх `tree-sitter-language-pack` добавлен обход AST для 3 грамматик Tier B MVP (`javascript`, `typescript`, `tsx`: классы, интерфейсы, функции, методы, стрелочные функции, ES-модули и CommonJS `require`), а `resolver.py` связывает внутренние модули Python (flat / `src/`-layout) и JS/TS (`./`, `../`, `index.*`).
4. **Режим полного аудита и защита квоты (`review/scan.py`):** `check --all` строит синтетический diff по карте (исключая не-код и опционально `--no-tests`, фильтруясь через `-p/--path`), с `--dry-run` показывает план чанков/кэша и требует подтверждения при `> 10` некэшированных удалённых запросах.
5. **Упаковка в один бинарник (`scripts/build_binary.py`, `install.sh`, `install.ps1`):** PyInstaller-сборка и установщики под Linux (`/usr/local/bin`), macOS и Windows с автонастройкой автодополнения оболочки.
6. **Строгий офлайн-режим (`fetch_grammars = false`):** флаг контролирует и prefetch, и пофайловую проверку без сетевых загрузок.
7. **Эвристическое маскирование секретов (`secrets.py` + `tests/fixtures/secrets_corpus.json`):** не портит длинные идентификаторы и обращения к свойствам (`password = user.password`), маскируя известные ключи провайдеров, PEM-блоки, JWT, высокоэнтропийные строковые литералы и строковые значения чувствительных переменных (best-effort, без 100% гарантии; полнота проверяется на корпусе из 52 образцов).
8. **Полный анализ inline-директив игнорирования:** `# code-reviewer: ignore` и `# code-reviewer: ignore-file` читаются из полного содержимого проверяемой версии файла (рабочее дерево или `git show <ref>:<path>`), а не только из добавленных `+`-строк diff.
9. **Единый JSON-контракт с LLM:** промпт запрашивает `{"findings": [...]}` с обязательным полем `evidence` в соответствии с `response_format={"type": "json_object"}`, при этом парсер принимает и объект с ключом `findings`, и массив `[...]`, и одиночный объект находки.
10. **Двухуровневая пост-валидация:** уровень 1 (`filter_to_paths`) отсеивает пути вне diff и переписывает сокращённый путь на канонический с пересчётом ID; уровень 2 (`validate_evidence`) сверяет номер строки (`±2` от изменённого участка) и дословную цитату `evidence` с исходником, учитывая отклонённые замечания в `ReviewResult.rejected`.
11. **Автономные `demo` и `eval`:** работают даже без установленного `git` в системе, формируя unified diff через `difflib`.
