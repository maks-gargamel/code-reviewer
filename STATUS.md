# Статус проекта `code-reviewer`

Документ служит точкой быстрого входа для нового чата или разработчика: текущая готовность, результаты проверок и живых тестов, особенности окружения и открытый бэклог.

---

## 1. Текущее состояние и git-история

- **Версия пакета:** `0.2.3` ([pyproject.toml](pyproject.toml), [__init__.py](src/code_reviewer/__init__.py)) — **MVP реализован и согласован с ТЗ (Python + JS/TS/TSX)**.
- **Последний релизный тег на GitHub:** `v0.2.3` (Linux + Windows, опционально macOS).
- **Ключевые коммиты на `main`:**
  - `81b2f6a` — упаковка в автономный бинарник PyInstaller, `install.sh`, `install.ps1`, GitHub Release workflow.
  - `4181a0d` — группа CLI-команд `keys` (`add`, `list`, `remove`, `clear`).
  - `69ec85b` — AST-дополнение [ts_ast.py](src/code_reviewer/indexing/parsers/ts_ast.py) для Tier B (`javascript`, `typescript`, `tsx`), улучшение [resolver.py](src/code_reviewer/indexing/resolver.py), `MAP_VERSION = 2`.
  - `230af96` — автоматическая точка отсчёта `last_reviewed_commit` в `init` и полный аудит репозитория `check --all` ([scan.py](src/code_reviewer/review/scan.py)).
  - **Доработки под требования ТЗ / ЛР №1:**
    - двухуровневая пост-валидация находок (`filter_to_paths` → `validate_evidence` с обязательной цитатой `evidence`, допуском строки `±2` и учётом `rejected` в отчётах и `history.jsonl`);
    - корпус тестовых секретов [secrets_corpus.json](tests/fixtures/secrets_corpus.json) (52 образца: 34 позитивных + 18 негативных; полнота эвристики ≥ 95%, 0 ложных срабатываний) и явный дисклеймер по приватности и 152-ФЗ;
    - дефолты гарантированного профиля: `llm.timeout = 120.0`, `review.max_chunk_tokens = 4000`;
    - расширенный отчёт `eval`: `dataset_version`, `incomplete_cases` и 95% доверительный интервал Уилсона (`recall_ci95`, `precision_ci95`);
    - скрипт воспроизводимых замеров НФТ-2 и НФТ-3 ([benchmark_nfr.py](scripts/benchmark_nfr.py)).

---

## 2. Результаты проверок качества кода

Все проверки выполняются командой `export PATH="$HOME/.local/bin:$PATH"` и далее через `uv run`:

| Проверка | Результат |
|---|---|
| `uv run ruff check src tests scripts` | Запускается в CI / локальном окружении |
| `uv run mypy src` | Строгая проверка типов (0 ошибок) |
| `uv run pytest -v` | Модульные и интеграционные тесты в 24 файлах |
| Корпус секретов (`secrets_corpus.json`, 52 образца) | **33/34 (97.1%)** позитивных замаскировано, **0/18** ложных срабатываний |

---

## 3. Результаты пилотных замеров (эталонная конфигурация)

Конфигурация машины замеров: AMD Ryzen 5 3600X (6C/12T), 16 ГБ RAM, SSD (`rota = 0`), Fedora Linux. Конфигурация в `.code-reviewer/config.toml`: `base_url = "https://generativelanguage.googleapis.com/v1beta/openai"`, `model = "gemini-3.5-flash"`.

1. **`uv run cr init`** (без LLM):
   - построена карта: **`117` файлов** за `213 мс`, **`771` символ**, **`314` внутренних связей**, `318` внешних;
   - автоматически зафиксирована точка отсчёта для `--since-last`: `230af96679`.
2. **`uv run cr doctor`**:
   - **`проблем: 0`**, предупреждений `2` (не установлен `pre-commit` хук и пуста история `check`), ключи обнаружены (`6 шт.`).
3. **`uv run cr check --all --no-tests --dry-run`** (без LLM):
   - **`61` кодовый файл**, оценка токенов и числа запросов до вызова API.
4. **Пилотный прогон `eval` (MVP-набор: 19 кейсов — 14 Python + 5 JS):**
   - Одиночный кейс (`bare_except`): `TP=1, FN=0, FP=0`, `precision 100%`, `recall 100%`, `39.61 с`.
   - Пилотный прогон по 19 кейсам MVP: `17/19` ответили без ложных срабатываний, `2` кейса (`dict_keyerror`, `float_equality`) завершились по сетевому таймауту чтения и учтены как пропуски → оценочно **`precision ≈ 100%` · `recall ≈ 89%` (95% ДИ Уилсона ≈ `[69%; 97%]`) · `F1 ≈ 94%`**. Значения носят оценочный характер (не критерий приёмки до расширения набора до 100–150 кейсов).

---

## 4. Локальное окружение разработки

- **Менеджер пакетов и Python:** `uv` установлен в `~/.local/bin/uv` (для новых shell-сессий — `export PATH="$HOME/.local/bin:$PATH"`). Требуется Python `>= 3.12` (целевой рантайм — `3.14`).
- **Системные пакеты:** `git`, `curl`, `graphviz`, `binutils` (`objdump` нужен для локальной сборки PyInstaller).
- **Служебные каталоги (в `.gitignore`, не коммитить):**
  - `.code-reviewer/` — локальные `keys.txt` (`chmod 600`), `config.toml`, `map.json`, `state.json`, `eval-cache/`;
  - `dist/` — локально собранный автономный бинарник.

---

## 5. Открытый бэклог и следующие шаги

1. **Серийные замеры НФТ-2 и НФТ-3:** прогнать `uv run python scripts/benchmark_nfr.py --mode index` (100 прогонов, 500 файлов) и `--mode review` (30 прогонов без кэша).
2. **Расширение eval-набора (Этап 2):** довести набор до 100–150 кейсов (включая 20–30 TypeScript-кейсов) и сравнить с базовым уровнем линтеров (`ruff`, `eslint`).
