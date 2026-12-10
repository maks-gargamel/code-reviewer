from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from code_reviewer.cli.app import app
from code_reviewer.core.config import Config
from code_reviewer.core.errors import LLMError, UsageAppError
from code_reviewer.llm.client import FallbackLLMClient, client_from_config
from code_reviewer.llm.local_models import (
    add_local_model,
    clear_local_models,
    global_local_models_path,
    list_ollama_installed_models,
    load_local_models,
    project_local_models_path,
    remove_local_model,
    resolve_active_local_model,
    select_local_model,
)
from conftest import json_chat_response, mock_transport

runner = CliRunner()


def test_local_models_crud_and_switching(tmp_path: Path):
    store_path = project_local_models_path(tmp_path)

    # Параметры определяются автоматически из тега после ':'
    added1, entry1, active1 = add_local_model(
        store_path,
        "qwen2.5-coder:7b",
        comment="быстрая",
    )
    assert added1 is True
    assert entry1.parameters == "7B"
    assert active1 is True

    # Если тег без размера параметров, поле остаётся пустым
    added_latest, entry_latest, _ = add_local_model(store_path, "llama3:latest")
    assert added_latest is True
    assert entry_latest.parameters == ""

    # Явное переопределение параметров
    added2, entry2, active2 = add_local_model(
        store_path,
        "qwen2.5-coder:14b",
        "14.8b",
        base_url="http://127.0.0.1:11434/v1/",
    )
    assert added2 is True
    assert entry2.parameters == "14.8B"
    assert entry2.base_url == "http://127.0.0.1:11434/v1"
    assert active2 is False

    # Переключение по номеру и по имени
    switched = select_local_model(store_path, "3")
    assert switched.name == "qwen2.5-coder:14b"
    assert resolve_active_local_model(tmp_path) == switched

    switched_back = select_local_model(store_path, "qwen2.5-coder:7b")
    assert switched_back.name == "qwen2.5-coder:7b"

    # Удаление активной модели автоматически делает активной оставшуюся
    removed, new_active = remove_local_model(store_path, "1")
    assert removed.name == "qwen2.5-coder:7b"
    assert new_active == "llama3:latest"

    # Ошибочные цели
    with pytest.raises(UsageAppError, match="Некорректный номер"):
        select_local_model(store_path, "99")
    with pytest.raises(UsageAppError, match="не найдена"):
        select_local_model(store_path, "missing-model")

    existed, count = clear_local_models(store_path)
    assert existed is True
    assert count == 2
    assert load_local_models(store_path).models == []


def test_client_from_config_uses_remote_then_falls_back_to_ollama(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("CODE_REVIEWER_API_KEY", "k1,k2")
    add_local_model(global_local_models_path(), "qwen2.5-coder:7b", "7B")

    calls: list[tuple[str, str]] = []
    notifications: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        calls.append((str(request.url), str(payload["model"])))
        if "generativelanguage.googleapis.com" in str(request.url):
            return json_chat_response(status_code=429)
        return json_chat_response('{"findings": []}')

    cfg = Config()
    cfg.llm.api_key_file = ""
    client = client_from_config(
        cfg,
        tmp_path,
        transport=mock_transport(handler),
        on_fallback=lambda reason, model: notifications.append((reason, model)),
    )
    assert isinstance(client, FallbackLLMClient)
    assert client.using_fallback is False

    # Первый вызов: оба ключа отдают 429 -> переключение на Ollama
    assert client.complete("s", "u") == '{"findings": []}'
    assert client.using_fallback is True
    assert client.model == "qwen2.5-coder:7b"
    assert len(notifications) == 1
    assert notifications[0][1] == "qwen2.5-coder:7b"

    # Второй вызов идёт сразу в Ollama без повторной попытки remote API
    assert client.complete("s", "u2") == '{"findings": []}'
    assert len(notifications) == 1
    gemini_url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert calls == [
        (gemini_url, "gemini-3.5-flash"),
        (gemini_url, "gemini-3.5-flash"),
        ("http://localhost:11434/v1/chat/completions", "qwen2.5-coder:7b"),
        ("http://localhost:11434/v1/chat/completions", "qwen2.5-coder:7b"),
    ]


def test_client_from_config_uses_ollama_when_no_api_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("CODE_REVIEWER_API_KEY", raising=False)
    add_local_model(project_local_models_path(tmp_path), "codellama:13b", "13B")

    seen: list[tuple[str, str]] = []
    notifications: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen.append((str(request.url), str(payload["model"])))
        return json_chat_response('{"findings": []}')

    cfg = Config()
    cfg.llm.api_key_file = ""
    client = client_from_config(
        cfg,
        tmp_path,
        transport=mock_transport(handler),
        on_fallback=lambda reason, model: notifications.append((reason, model)),
    )
    assert client.is_local is True
    assert client.complete("s", "u") == '{"findings": []}'
    assert seen == [("http://localhost:11434/v1/chat/completions", "codellama:13b")]
    assert notifications == [("API-ключи не заданы", "codellama:13b")]


def test_client_from_config_errors_when_no_keys_and_no_local_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("CODE_REVIEWER_API_KEY", raising=False)
    cfg = Config()
    cfg.llm.api_key_file = ""

    with pytest.raises(LLMError, match="CODE_REVIEWER_API_KEY"):
        client_from_config(cfg, tmp_path)


def test_client_fallback_failure_reports_both_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("CODE_REVIEWER_API_KEY", "bad-key")
    add_local_model(global_local_models_path(), "qwen2.5-coder:7b", "7B")

    def handler(request: httpx.Request) -> httpx.Response:
        if "generativelanguage.googleapis.com" in str(request.url):
            return json_chat_response(status_code=401)
        raise httpx.ConnectError("connection refused", request=request)

    cfg = Config()
    cfg.llm.api_key_file = ""
    client = client_from_config(cfg, tmp_path, transport=mock_transport(handler))

    with pytest.raises(LLMError, match="Ollama") as exc_info:
        client.complete("s", "u")
    assert "401" in str(exc_info.value)


def test_list_ollama_installed_models():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://localhost:11434/api/tags"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "qwen2.5-coder:7b", "details": {"parameter_size": "7.6B"}},
                    {"name": "deepseek-coder-v2:16b", "details": {"parameter_size": "15.7B"}},
                ]
            },
        )

    models = list_ollama_installed_models(transport=mock_transport(handler))
    assert models == [
        ("qwen2.5-coder:7b", "7.6B"),
        ("deepseek-coder-v2:16b", "15.7B"),
    ]


def test_cli_models_commands(project: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(project)

    add1 = runner.invoke(app, ["models", "add", "qwen2.5-coder:7b", "-c", "быстрая"])
    assert add1.exit_code == 0, add1.output
    assert "qwen2.5-coder:7b" in add1.output
    assert "(7B)" in add1.output
    assert "(активна)" in add1.output

    add2 = runner.invoke(app, ["models", "add", "qwen2.5-coder:14b", "-p", "14.8b", "--use"])
    assert add2.exit_code == 0, add2.output
    assert "qwen2.5-coder:14b" in add2.output
    assert "(активна)" in add2.output

    listed = runner.invoke(app, ["models", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    data = json.loads(listed.output)
    assert data["active"] == "qwen2.5-coder:14b"
    assert [m["parameters"] for m in data["models"]] == ["7B", "14.8B"]

    used = runner.invoke(app, ["models", "use", "1"])
    assert used.exit_code == 0, used.output
    assert "qwen2.5-coder:7b" in used.output

    removed = runner.invoke(app, ["models", "remove", "2"])
    assert removed.exit_code == 0, removed.output

    cleared = runner.invoke(app, ["models", "clear"])
    assert cleared.exit_code == 0, cleared.output
    assert "Удалено моделей: 1" in cleared.output
