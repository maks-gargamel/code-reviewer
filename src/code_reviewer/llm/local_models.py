"""Реестр локальных моделей (Ollama) и переключение активной модели."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from ..core.config import (
    DEFAULT_OLLAMA_URL,
    LOCAL_MODELS_NAME,
    global_config_path,
    service_dir,
)
from ..core.errors import LLMError, UsageAppError
from ..core.fs import atomic_write_text

_PARAM_PATTERN = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([bmkBMK])\s*$")
_TAG_PARAM_PATTERN = re.compile(r"(?:^|[-_])(\d+(?:\.\d+)?)([bmkBMK])(?=$|[-_])")


@dataclass(slots=True)
class LocalModel:
    """Описание зарегистрированной локальной модели."""

    name: str
    parameters: str = ""
    base_url: str = ""
    comment: str = ""


@dataclass(slots=True)
class LocalModelsStore:
    """Список локальных моделей и имя текущей активной модели."""

    active: str = ""
    models: list[LocalModel] = field(default_factory=list)


def global_local_models_path() -> Path:
    """Путь к глобальному реестру локальных моделей пользователя."""
    return global_config_path().parent / LOCAL_MODELS_NAME


def project_local_models_path(root: Path) -> Path:
    """Путь к проектному реестру локальных моделей."""
    return service_dir(root) / LOCAL_MODELS_NAME


def resolve_local_models_path(root: Path | None = None, *, project: bool = False) -> Path:
    """Определить файл реестра (проектный при --project, иначе глобальный)."""
    if project and root is not None:
        return project_local_models_path(root)
    return global_local_models_path()


def _infer_parameters_from_name(name: str) -> str:
    if ":" not in name:
        return ""
    tag = name.rsplit(":", 1)[1]
    match = _TAG_PARAM_PATTERN.search(tag)
    if not match:
        return ""
    return f"{match.group(1)}{match.group(2).upper()}"


def _normalize_parameters(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if not cleaned:
        return ""
    match = _PARAM_PATTERN.match(cleaned)
    if match:
        number = match.group(1).replace(",", ".")
        suffix = match.group(2).upper()
        return f"{number}{suffix}"
    return cleaned


def load_local_models(path: Path) -> LocalModelsStore:
    """Загрузить реестр локальных моделей из JSON-файла."""
    if not path.is_file():
        return LocalModelsStore()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LLMError(f"не удалось прочитать реестр локальных моделей {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise LLMError(f"некорректный формат реестра локальных моделей {path}")

    active = str(data.get("active", "") or "").strip()
    raw_models = data.get("models", [])
    if not isinstance(raw_models, list):
        raise LLMError(f"некорректное поле models в {path}")

    models: list[LocalModel] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        parameters = str(item.get("parameters", "") or "").strip()
        if not name:
            continue
        models.append(
            LocalModel(
                name=name,
                parameters=parameters,
                base_url=str(item.get("base_url", "") or "").strip(),
                comment=str(item.get("comment", "") or "").strip(),
            )
        )
    return LocalModelsStore(active=active, models=models)


def save_local_models(path: Path, store: LocalModelsStore) -> None:
    """Атомарно сохранить реестр локальных моделей на диск."""
    payload = {
        "active": store.active,
        "models": [asdict(item) for item in store.models],
    }
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def resolve_active_local_model(root: Path | None = None) -> LocalModel | None:
    """Найти активную локальную модель (сначала проектную, затем глобальную)."""
    candidates: list[Path] = []
    if root is not None:
        candidates.append(project_local_models_path(root))
    candidates.append(global_local_models_path())

    for path in candidates:
        store = load_local_models(path)
        if not store.models:
            continue
        for item in store.models:
            if item.name == store.active:
                return item
        return store.models[0]
    return None


def _find_model_index(store: LocalModelsStore, target: str) -> int:
    cleaned = target.strip()
    if not cleaned:
        raise UsageAppError("Укажите имя модели или её номер из `models list`.")
    if not store.models:
        raise UsageAppError("Локальные модели ещё не добавлены (`code-reviewer models add`).")

    if cleaned.isdigit():
        idx = int(cleaned) - 1
        if 0 <= idx < len(store.models):
            return idx
        raise UsageAppError(
            f"Некорректный номер модели: {cleaned} (доступно: 1..{len(store.models)})."
        )

    for idx, item in enumerate(store.models):
        if item.name == cleaned:
            return idx
    raise UsageAppError(f"Локальная модель '{cleaned}' не найдена.")


def add_local_model(
    path: Path,
    name: str,
    parameters: str = "",
    *,
    base_url: str = "",
    comment: str = "",
    activate: bool = False,
) -> tuple[bool, LocalModel, bool]:
    """Добавить или обновить локальную модель в реестре."""
    cleaned_name = name.strip()
    if not cleaned_name:
        raise UsageAppError("Имя модели не может быть пустым.")
    if any(ch.isspace() for ch in cleaned_name):
        raise UsageAppError("Имя модели не должно содержать пробелы (пример: qwen2.5-coder:7b).")

    norm_params = _normalize_parameters(parameters) or _infer_parameters_from_name(cleaned_name)
    clean_url = base_url.strip().rstrip("/")
    clean_comment = " ".join(comment.split())

    store = load_local_models(path)
    entry = LocalModel(
        name=cleaned_name,
        parameters=norm_params,
        base_url=clean_url,
        comment=clean_comment,
    )

    added = True
    for idx, existing in enumerate(store.models):
        if existing.name == cleaned_name:
            store.models[idx] = entry
            added = False
            break
    else:
        store.models.append(entry)

    if activate or not store.active or len(store.models) == 1:
        store.active = cleaned_name

    save_local_models(path, store)
    return added, entry, store.active == cleaned_name


def select_local_model(path: Path, target: str) -> LocalModel:
    """Переключить активную локальную модель по имени или номеру."""
    store = load_local_models(path)
    idx = _find_model_index(store, target)
    selected = store.models[idx]
    store.active = selected.name
    save_local_models(path, store)
    return selected


def remove_local_model(path: Path, target: str) -> tuple[LocalModel, str]:
    """Удалить локальную модель по имени или номеру."""
    store = load_local_models(path)
    idx = _find_model_index(store, target)
    removed = store.models.pop(idx)
    if store.active == removed.name:
        store.active = store.models[0].name if store.models else ""
    save_local_models(path, store)
    return removed, store.active


def clear_local_models(path: Path) -> tuple[bool, int]:
    """Удалить файл реестра локальных моделей."""
    if not path.exists():
        return False, 0
    count = len(load_local_models(path).models)
    path.unlink(missing_ok=True)
    return True, count


def _ollama_api_root(ollama_url: str) -> str:
    cleaned = (ollama_url or DEFAULT_OLLAMA_URL).strip().rstrip("/")
    if cleaned.endswith("/v1"):
        cleaned = cleaned[:-3].rstrip("/")
    return cleaned


def list_ollama_installed_models(
    ollama_url: str = DEFAULT_OLLAMA_URL,
    *,
    timeout: float = 3.0,
    transport: httpx.BaseTransport | None = None,
) -> list[tuple[str, str]]:
    """Запросить список скачанных моделей у локального сервера Ollama (`/api/tags`)."""
    tags_url = _ollama_api_root(ollama_url) + "/api/tags"
    try:
        with httpx.Client(timeout=timeout, transport=transport, follow_redirects=True) as client:
            response = client.get(tags_url)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise LLMError(
            f"не удалось подключиться к Ollama ({tags_url}): {exc}.\n"
            "Запустите Ollama командой `ollama serve`."
        ) from exc

    if response.status_code >= 400:
        raise LLMError(
            f"сервер Ollama вернул HTTP {response.status_code} на {tags_url}: "
            f"{response.text[:200]}"
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise LLMError(f"некорректный JSON от Ollama ({tags_url}): {exc}") from exc

    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        return []

    result: list[tuple[str, str]] = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        details = item.get("details")
        param_size = ""
        if isinstance(details, dict):
            param_size = str(details.get("parameter_size", "") or "").strip()
        result.append((name, param_size))
    return result
