# `code-reviewer` (`cr`)

Локальный AI код-ревьюер, который анализирует изменения (`git diff`) или весь репозиторий в контексте **всей кодовой базы**: карты символов, сигнатур, docstring и графа зависимостей.

В отличие от простых обёрток, отправляющих в языковую модель только изолированный патч, `code-reviewer` предварительно строит локальную карту проекта **без вызовов LLM** (через Python `ast` и `tree-sitter`). Во время ревью модель получает изменённые участки вместе с компактными сигнатурами реально связанных по графу файлов. Это повышает точность анализа, снижает расход токенов и позволяет работать как с облачными API, так и полностью локально через **Ollama**.

Команды **`code-reviewer`** и **`cr`** полностью равнозначны.

---

## Содержание

1. [Как это работает](#как-это-работает)
2. [Поддерживаемые языки и граф зависимостей](#поддерживаемые-языки-и-граф-зависимостей)
3. [Установка и сборка](#установка-и-сборка)
4. [Быстрый старт](#быстрый-старт)
5. [Команды CLI](#команды-cli)
   - [`init` и `status` — индексация и состояние карты](#init-и-status--индексация-и-состояние-карты)
   - [`map` — навигация по карте и графу зависимостей](#map--навигация-по-карте-и-графу-зависимостей)
   - [`check` — запуск AI-ревью](#check--запуск-ai-ревью)
   - [`keys` — управление API-ключами](#keys--управление-api-ключами)
   - [`models` — локальные модели Ollama и автопереключение](#models--локальные-модели-ollama-и-автопереключение)
   - [`demo` и `doctor` — демонстрация и диагностика](#demo-и-doctor--демонстрация-и-диагностика)
6. [Конфигурация (`config.toml`) и приватность](#конфигурация-configtoml-и-приватность)
7. [Разработка и тестирование](#разработка-и-тестирование)

---

## Как это работает

Инструмент работает по **двухпроходной схеме**:

1. **Проход 1 (`init` — полностью локально, без LLM):**
   - обходит репозиторий с учётом `.gitignore` и правил `[map].ignore`;
   - извлекает классы, функции, методы, сигнатуры, аннотации типов, декораторы, docstrings и импорты;
   - разрешает внутренние импорты в граф зависимостей и сохраняет карту в `.code-reviewer/map.json` (`MAP_VERSION = 2`).
2. **Проход 2 (`check` / `check --all` — анализ через LLM):**
   - собирает `git diff` (или все кодовые файлы из карты при `--all`);
   - маскирует секреты и токены до отправки в облачный API (`<REDACTED_SECRET>`);
   - разбивает изменения на чанки по связным компонентам графа и добавляет сигнатуры связанных модулей;
   - отправляет запрос в OpenAI-совместимый API (или локальную Ollama) с кэшированием ответов и вращающимся индикатором прогресса в терминале;
   - выполняет двухуровневую пост-валидацию ответа: отсекает файлы вне diff (`filter_to_paths`) и проверяет номер строки (`±2`) и цитату `evidence` по исходному коду (`validate_evidence`);
   - выводит результат в формате `table`, `json` или `md`.

```mermaid
flowchart LR
    A["Репозиторий и .gitignore"] --> B["Проход 1: init (AST / tree-sitter)"]
    B --> C[".code-reviewer/map.json (MAP_VERSION = 2)"]
    D["git diff или check --all"] --> E["Маскирование секретов"]
    C --> F["Чанкинг по графу и контекст связей"]
    E --> F
    F --> G["Облачный API (KeyPool) или Ollama"]
    G --> H["filter_to_paths -> validate_evidence"]
    H --> I["Отчёт: table / json / md"]
```

---

## Поддерживаемые языки и граф зависимостей

| Уровень | Языки и расширения | Механизм | Что извлекается |
|---|---|---|---|
| **Tier A** | **Python** (`.py`, `.pyi`, `.pyw`) | `stdlib ast` (`PythonAdapter`), без внешних зависимостей | Классы, методы, функции (`async def`, вложенные), константы, аннотации типов, декораторы, docstrings, импорты; фиксация `SyntaxError` |
| **Tier B** | **JavaScript** (`.js`, `.jsx`, `.mjs`, `.cjs`), **TypeScript** (`.ts`, `.mts`, `.cts`), **TSX** (`.tsx`) | `tree-sitter-language-pack` + `ts_ast.py` | Классы, интерфейсы, функции, методы, стрелочные функции, константы, doc-комментарии, импорты (ES-модули и CommonJS) |
| **Tier D** | Остальные языки, конфиги и разметка (`.sh`, `.sql`, `.yaml`, `.toml`, `.md`, `Dockerfile`, `Makefile` и др.) | `PlainAdapter` | Язык по расширению, число строк (LOC), первый комментарий; в LLM-ревью `git diff` участвуют наравне с кодом |

**Ключевые особенности индексации:**
- **Три типа связей графа:** `internal` (файл внутри репозитория), `external` (внешняя библиотека), `unresolved` (не найденный локальный модуль).
- **Разрешение путей:** Python (`flat` и `src/`-layout) и JS/TS/TSX (относительные пути `./`, `../`, включая `index.*`).
- **Исключение `if TYPE_CHECKING:` в Python:** импорты внутри `if TYPE_CHECKING:` не добавляются в граф, чтобы не создавать ложных циклических зависимостей.
- **Инкрементальное обновление:** повторный `init` и автоматическое обновление перед `check` переразбирают только изменённые файлы (по размеру и `mtime`).
- **Строгий офлайн-режим:** при `map.fetch_grammars = false` код не скачивает грамматики `tree-sitter` из сети (недоступные языки безопасно разбираются через `PlainAdapter`).

---

## Установка и сборка

### 1. Готовый автономный бинарник (Python не требуется)

Сборки для **Linux (`x86_64`)**, **macOS (`arm64`)** и **Windows (`x86_64`)** публикуются в [GitHub Releases](https://github.com/maks-gargamel/code-reviewer/releases). Установщики автоматически устанавливают `code-reviewer` и короткий алиас `cr`, проверяют контрольную сумму `SHA-256` и настраивают автодополнение команд для текущей оболочки.

#### Linux / macOS (`install.sh`)

```bash
curl -fsSL https://raw.githubusercontent.com/maks-gargamel/code-reviewer/main/install.sh | sh
```

Удаление установленных файлов:

```bash
curl -fsSL https://raw.githubusercontent.com/maks-gargamel/code-reviewer/main/install.sh | sh -s -- --uninstall
```

Поддерживаемые опции `./install.sh`:
- `--version <tag>` — конкретный релиз GitHub (например, `v0.2.3`; по умолчанию `latest`);
- `--dir <path>` — каталог установки (по умолчанию `/usr/local/bin`);
- `--local <path>` — установить уже собранный локальный бинарник без скачивания;
- `--uninstall` — удалить `code-reviewer` и `cr`.

#### Windows (`install.ps1`, PowerShell)

```powershell
irm https://raw.githubusercontent.com/maks-gargamel/code-reviewer/main/install.ps1 | iex
```

Удаление:

```powershell
$env:CR_UNINSTALL=1; irm https://raw.githubusercontent.com/maks-gargamel/code-reviewer/main/install.ps1 | iex
```

Параметры (через переменные окружения перед запуском):
- `$env:CR_VERSION` — тег релиза (по умолчанию `latest`);
- `$env:CR_INSTALL_DIR` — каталог установки (по умолчанию `$env:LOCALAPPDATA\Programs\code-reviewer`);
- `$env:CR_LOCAL_BINARY` — путь к локальному `.exe` вместо скачивания.

### 2. Локальная сборка бинарника из исходников

На Linux предварительно установите `binutils` (`sudo apt install -y binutils` или аналог):

```bash
uv sync --all-extras
uv run python scripts/build_binary.py --checksum
./install.sh --local dist/code-reviewer --dir "$HOME/.local/bin"
```

### 3. Установка для разработки (`Python >= 3.12`)

```bash
uv sync --all-extras   # полная установка (tree-sitter, pytest, ruff, mypy, pyinstaller)
# или через pip:
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[treesitter]"
```

---

## Быстрый старт

```bash
# 1. Проверить работу пайплайна без интернета, ключа и git
cr demo

# 2. Построить локальную карту репозитория (без запросов к LLM)
cd /path/to/repo
cr init
cr status

# 3. Настроить облачный ключ ИЛИ локальную модель Ollama:
cr keys add -c "gemini"                  # вариант А: облачный API-ключ
cr models ollama                         # вариант Б: посмотреть модели в Ollama
cr models add qwen2.5-coder:7b           # добавить локальную модель Ollama

# 4. Изучить карту и зависимости проекта
cr map files --lang python
cr map outline src/app/service.py
cr map deps src/app/service.py --depth 2
cr map cycles

# 5. Посмотреть собранный промпт без вызова модели и запустить ревью
cr check --dry-run
cr check                                 # текущие изменения (staged или working tree)
cr check --last                          # последний коммит
cr check --all --no-tests -p src/        # аудит папки src/ целиком
```

---

## Команды CLI

Базовые глобальные опции: `-V` / `--version` и `-h` / `--help`.

| Команда | Назначение | Запросы к LLM |
|---|---|---|
| `init` | Инициализировать `.code-reviewer/` и построить/обновить карту репозитория | Нет |
| `status` | Показать ветку, `HEAD`, статистику карты и устаревшие файлы | Нет |
| `map` | Навигация по карте и графу (`files`, `outline`, `deps`, `cycles`, `search`) | Нет |
| `check` | Запустить AI-ревью изменений или всего репозитория (`--all`) | Да (кроме `--dry-run`) |
| `keys` | Управление пулом API-ключей (`add`, `list`, `remove`, `clear`) | Нет |
| `models` | Управление локальными моделями Ollama (`ollama`, `add`, `list`, `use`, `remove`, `clear`) | Нет |
| `demo` | Офлайн-демонстрация пайплайна на встроенном примере | Нет |
| `doctor` | Диагностика окружения, Git, парсеров, конфига, ключей и локальных моделей | Нет |

---

### `init` и `status` — индексация и состояние карты

```bash
cr init
cr status [--json]
```

- **`init`** создаёт шаблон `.code-reviewer/config.toml` (если его ещё нет), добавляет `.code-reviewer/` в `.gitignore` и строит или инкрементально обновляет `.code-reviewer/map.json` без обращений к LLM.
- **`status`** выводит текущую ветку, `HEAD`, дату последнего ревью, количество файлов/символов/связей, распределение по языкам и список устаревших файлов (`--json` выводит в JSON).

---

### `map` — навигация по карте и графу зависимостей

Все 5 подкоманд работают **локально** по `.code-reviewer/map.json`:

```bash
cr map files [--lang LANG] [--limit N]
cr map outline PATH
cr map deps PATH [--depth N]
cr map cycles
cr map search QUERY [--limit N]
```

| Подкоманда | Что делает |
|---|---|
| `map files` | Список проиндексированных файлов с фильтром `--lang` и ограничением `--limit` |
| `map outline PATH` | Структура файла: классы, методы, функции, сигнатуры с типами, константы и docstring |
| `map deps PATH` | Зависимости файла и файлы, которые зависят от него, на глубину `--depth` (по умолчанию `1`) |
| `map cycles` | Поиск циклических зависимостей в графе алгоритмом Косараджу |
| `map search QUERY` | Поиск символов по подстроке имени или сигнатуры по всей карте |

---

### `check` — запуск AI-ревью

```bash
cr check [--last | --all [-p|--path PATH]... [--no-tests] [-y|--yes]]
         [--dry-run] [--format table|json|md] [--output FILE]
```

Перед анализом `check` автоматически дообновляет карту для изменённых файлов.

#### Режимы выбора изменений

| Режим | Что проверяется |
|---|---|
| *(без флагов)* | `auto`: **staged**-изменения (если индекс не пуст), иначе правки рабочего дерева + новые untracked текстовые файлы |
| `--last` | Последний коммит (`HEAD`) |
| `--all` | Полное сканирование всех кодовых файлов из карты (`map.json`) |

Дополнительные опции для `--all`:
- `-p`, `--path PATH` — ограничить сканирование указанными файлами или папками (можно передавать несколько раз);
- `--no-tests` — пропустить тестовые файлы и каталоги (`tests/`, `test_*`, `*_test.*`, `*.spec.*` и др.);
- `-y`, `--yes` — подтвердить запуск без вопроса, если требуется больше `10` некэшированных запросов к внешнему API.

#### Просмотр промпта и форматы вывода

- `--dry-run` — вывести собранные `system` и `user` промпты (или таблицу плана чанков при `--all`) и оценку числа токенов без вызова LLM.
- `--format table|json|md` — формат отчёта (`table` по умолчанию).
- `--output FILE` — сохранить отчёт в файл (при `table` сохраняется в Markdown; отчёты лучше сохранять вне рабочего дерева или в игнорируемую папку, чтобы не попадали в следующий `diff`).

#### Фильтрация галлюцинаций и коды возврата

- **Двухуровневая пост-валидация:** `filter_to_paths` (отсев файлов вне проверяемого diff) → `validate_evidence` (проверка номера строки `±2` от изменённого участка и дословной цитаты `evidence` по исходному тексту файла; отклонённые учитываются в `rejected`).
- **Нет тихого отбрасывания:** файлы, не поместившиеся в лимиты чанков/файлов, фиксируются в `omitted` и отображаются в промпте и отчёте.
- **Коды возврата:**
  - `0` — замечаний нет или все ниже порога `output.fail_on`;
  - `1` — найдены замечания `>= output.fail_on` или `doctor` обнаружил критическую ошибку (`FAIL`);
  - `2` — ошибка аргументов CLI, конфига, `git`, отсутствующей карты (`init` не выполнен) или LLM API.

---

### `keys` — управление API-ключами

```bash
cr keys add [KEY] [-c|--comment TEXT] [--stdin]
cr keys list [--json]
cr keys remove INDEX
cr keys clear
```

- Ключи сохраняются в `.code-reviewer/keys.txt` с правами `0600` (на POSIX); `.code-reviewer/` автоматически добавляется в `.gitignore`. Без аргумента `KEY` ключ запрашивается скрытым вводом; `--stdin` читает ключ из стандартного ввода.
- Также поддерживается переменная окружения `CODE_REVIEWER_API_KEY` (один или несколько ключей через запятую или пробел).
- В выводе `keys list` и `doctor` ключи **всегда маскируются** (`AIza…1234`).
- Потокобезопасный `KeyPool` автоматически переключается на следующий ключ при ответах `401`, `403`, `429`, `5xx` (и `400` с ошибкой ключа).

---

### `models` — локальные модели Ollama и автопереключение

Программа умеет работать полностью локально через [Ollama](https://ollama.com/) — как в качестве **основного** режима (без API-ключей), так и как **автоматический резерв (fallback)**, если облачные ключи не заданы или их квота исчерпана.

```bash
cr models ollama [-u|--url URL]
cr models add NAME [-p|--params SIZE] [-u|--url URL] [-c|--comment TEXT] [--use] [--project]
cr models list [--json] [--project]
cr models use TARGET [--project]
cr models remove TARGET [--project]
cr models clear [--project]
```

| Подкоманда | Что делает |
|---|---|
| `models ollama` | Показывает модели, уже скачанные на локальном сервере Ollama (`ollama pull qwen2.5-coder:7b`) |
| `models add NAME` | Регистрирует модель для использования в `code-reviewer`. Размер параметров определяется автоматически из тега после `:` (например, `qwen2.5-coder:7b` → `7B`), при желании задаётся вручную через `-p`/`--params`; флаг `--use` сразу делает модель активной |
| `models list` | Показывает список добавленных моделей и текущую активную модель (`*`) |
| `models use TARGET` | Переключает активную модель по имени или номеру из `models list` (начиная с `1`) |
| `models remove TARGET` | Удаляет модель по имени или номеру |
| `models clear` | Удаляет файл реестра локальных моделей |

**Где хранится список моделей и как работает автопереключение:**
- По умолчанию используется глобальный реестр пользователя `~/.config/code-reviewer/local-models.json`. Флаг `--project` сохраняет отдельный реестр в `.code-reviewer/local-models.json` (при наличии проектного реестра он имеет приоритет).
- **Автоматический fallback (`llm.fallback_to_local = true`):**
  1. Если API-ключи не настроены, `check` сразу использует активную локальную модель Ollama;
  2. Если при работе с облачным API все ключи из пула вернули ошибку квоты/доступа/сети, клиент автоматически переключается на активную локальную модель Ollama без прерывания ревью.
- Для использования Ollama **напрямую** без попыток обращения в облако можно сразу указать в `.code-reviewer/config.toml`:
  ```toml
  [llm]
  provider = "ollama"
  base_url = "http://localhost:11434/v1"
  model = "qwen2.5-coder:7b"
  ```

---

### `demo` и `doctor` — демонстрация и диагностика

```bash
cr demo
cr doctor
```

- **`demo`** запускает полный цикл ревью на встроенном примере с SQL-инъекцией без интернета, API-ключа и `git` (полезно для быстрой проверки установки).
- **`doctor`** проверяет версию Python (`>= 3.12`), доступность `git`, корень репозитория, валидность `.code-reviewer/config.toml`, наличие карты `map.json` и её актуальность, установку `tree-sitter` и скачанные грамматики, наличие API-ключей и активную локальную модель Ollama.

---

## Конфигурация (`config.toml`) и приватность

Настройки загружаются в порядке приоритета: встроенные значения по умолчанию → `~/.config/code-reviewer/config.toml` → `.code-reviewer/config.toml`.

Базовый шаблон `.code-reviewer/config.toml` (создаётся при `cr init`):

```toml
[llm]
provider = "openai-compatible"   # "openai-compatible" | "ollama" | "local"
base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
model = "gemini-3.5-flash"
api_key_file = ".code-reviewer/keys.txt"
api_key_env = "CODE_REVIEWER_API_KEY"
ollama_url = "http://localhost:11434/v1"
fallback_to_local = true         # автопереход на Ollama при отсутствии/исчерпании ключей
temperature = 0.1
max_tokens = 2048
timeout = 120.0
retries = 3

[review]
strictness = "middle"            # junior | middle | senior
language = "ru"                  # ru | en
max_chunk_tokens = 4000
max_chunks = 3
context_depth = 1                # глубина графа зависимостей для контекста

[output]
format = "table"                 # table | json | md
fail_on = "warning"              # never | warning | error

[map]
ignore = []                      # дополнительные шаблоны исключений в стиле .gitignore
max_file_bytes = 1000000
fetch_grammars = true            # false запрещает загрузку грамматик tree-sitter из сети

[privacy]
redact_secrets = true            # маскировать токены/ключи/пароли перед отправкой в LLM
warn_on_remote = true            # разовое предупреждение при отправке кода во внешний API
```

<details>
<summary>Примеры настройки облачных провайдеров и LM Studio</summary>

- **OpenAI:** `base_url = "https://api.openai.com/v1"`, `model = "gpt-4o-mini"`
- **DeepSeek:** `base_url = "https://api.deepseek.com/v1"`, `model = "deepseek-chat"`
- **Groq:** `base_url = "https://api.groq.com/openai/v1"`, `model = "llama-3.3-70b-versatile"`
- **OpenRouter:** `base_url = "https://openrouter.ai/api/v1"`, `model = "google/gemini-2.5-flash"`
- **LM Studio (локально, ключ не нужен):** `provider = "local"`, `base_url = "http://127.0.0.1:1234/v1"`, `model = "local-model"`

</details>

### Приватность и содержимое `.code-reviewer/`

- При `privacy.redact_secrets = true` перед отправкой в LLM известные форматы ключей (`sk-...`, `ghp_...`, `glpat-...`, `AIza...`, `AKIA...`, JWT, PEM-блоки), строковые присваивания секретным полям и высокоэнтропийные литералы заменяются на `<REDACTED_SECRET>`. Для полной приватности без выхода кода за пределы компьютера используйте локальный режим через **Ollama**.
- Основные служебные файлы (добавляются в `.gitignore`): `config.toml`, `map.json`, `state.json`, `keys.txt`, `local-models.json` (при `--project`), `cache/` (кэш ответов по `sha256(model, system, user)`).

---

## Разработка и тестирование

```bash
uv sync --all-extras
uv run ruff check src tests scripts
uv run mypy src
uv run pytest
uv run code-reviewer demo
```
