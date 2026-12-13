# Справочник CLI `code-reviewer` (`cr`)

Обе точки входа (`code-reviewer` и `cr`) идентичны. Глобальные опции: `-v` / `--version` и `-h` / `--help` (показывает полное дерево команд, подкоманд и опций).

## Коды возврата

| Код | Значение |
|---|---|
| `0` | Успешное выполнение (или находки ниже порога `output.fail_on`) |
| `1` | Найдены замечания `>= output.fail_on` или `doctor` выявил критическую ошибку (`FAIL`) |
| `2` | Ошибка аргументов, конфигурации, git, отсутствующей карты или LLM API |

## Команды

### `init` и `status`

```bash
code-reviewer init
code-reviewer status [--json]
```

- `init` строит или инкрементально обновляет `.code-reviewer/map.json`, создаёт шаблон `.code-reviewer/config.toml` и добавляет `.code-reviewer/` в `.gitignore`. Работает полностью локально, без вызовов LLM.
- `status` показывает текущую ветку, `HEAD`, статистику карты, список устаревших файлов и время последнего ревью (`--json` выводит в формате JSON).

### `map` — навигация по карте и графу

```bash
code-reviewer map files [--lang LANG] [--limit N]
code-reviewer map outline PATH
code-reviewer map deps PATH [--depth N]
code-reviewer map cycles
code-reviewer map search QUERY [--limit N]
```

Все подкоманды работают локально по `.code-reviewer/map.json` без обращений к LLM.

### `check` — запуск AI-ревью

```bash
code-reviewer check [--last | --all [-p|--path PATH]... [--no-tests] [-y|--yes]]
                    [--dry-run] [--format table|json|md] [--output FILE]
```

- Без указания области проверки берутся staged-изменения (если индекс не пуст), иначе working tree + новые (untracked) текстовые файлы.
- `--last` проверяет последний коммит (`HEAD`).
- `--all` сканирует весь репозиторий по карте (пропуская документацию/конфиги без явного `-p`), с `--dry-run` заранее показывает таблицу чанков, попадания в кэш и число запросов к API, а при `> 10` некэшированных запросах к удалённому API требует подтверждения (или `-y`).
- `--dry-run` показывает собранные system/user промпты (или план `--all`) и оценку токенов без сетевых вызовов.
- `--format table|json|md` задаёт формат отчёта; `--output FILE` сохраняет результат в файл (при `table` записывается Markdown).
- Каждое замечание проходит двухуровневую пост-валидацию (`filter_to_paths` → `validate_evidence` с проверкой строки `±2` и дословной цитаты `evidence`); отклонённые замечания учитываются в отчёте (`rejected`).

### `keys` — управление API-ключами

```bash
code-reviewer keys add [KEY] [-c|--comment TEXT] [--stdin]
code-reviewer keys list [--json]
code-reviewer keys remove INDEX
code-reviewer keys clear
```

- `keys add` без аргумента запрашивает ключ скрытым вводом (не остаётся в истории shell); флаг `--stdin` читает ключ из стандартного ввода.
- Файл `.code-reviewer/keys.txt` записывается атомарно с правами `0600`, а `.code-reviewer/` при необходимости добавляется в `.gitignore`.
- `keys list` и `keys list --json` отображают ключи только в маскированном виде (исходные значения никогда не печатаются).

### `models` — локальные модели Ollama и fallback

```bash
code-reviewer models add NAME [--use]
code-reviewer models list [--json]
code-reviewer models use TARGET
code-reviewer models remove TARGET
code-reviewer models clear
```

- По умолчанию для ревью используются API-ключи (`keys`). Если ключей нет или все ключи исчерпаны/недоступны, `code-reviewer` автоматически переключается на активную локальную модель Ollama (если она добавлена через `models add` и `llm.fallback_to_local = true`).
- Реестр моделей хранится в `~/.config/code-reviewer/local-models.json`.

### `demo` и `doctor`

```bash
code-reviewer demo
code-reviewer doctor
```

- `demo` запускает полный цикл пайплайна на встроенном примере с SQL-инъекцией и записанным ответом (без ключа, сети и `git`).
- `doctor` проверяет Python (`>= 3.12`), Git, корень репозитория, валидность конфига, карту, `tree-sitter`, грамматики, API-ключи и активную локальную модель Ollama.
