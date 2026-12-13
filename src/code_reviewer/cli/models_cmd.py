"""CLI-команды управления локальными моделями (Ollama)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ..core.config import Config, service_dir
from ..llm.local_models import (
    add_local_model,
    clear_local_models,
    list_ollama_installed_models,
    load_local_models,
    remove_local_model,
    resolve_local_models_path,
    select_local_model,
)
from ..render.console import _s, console
from ..render.views import local_models_json, print_local_models
from .common import RootOption, cli_command, ensure_gitignore, resolve_root

models_app = typer.Typer(
    help="Управление локальными моделями (Ollama) и переключение между ними.",
    no_args_is_help=True,
)


def _target_store_path(root: Path, project: bool) -> Path:
    return resolve_local_models_path(root, project=project)


def _maybe_gitignore(root: Path, path: Path) -> None:
    try:
        inside_service_dir = path.resolve().is_relative_to(service_dir(root).resolve())
    except OSError:
        inside_service_dir = False
    if inside_service_dir:
        note = ensure_gitignore(root)
        if note:
            console.print(f"[dim]Git: {_s(note)}[/dim]")


def _format_params_suffix(parameters: str) -> str:
    return f" ({_s(parameters)})" if parameters else ""


@models_app.command("add")
@cli_command
def models_add(
    name: Annotated[
        str,
        typer.Argument(help="Название модели в Ollama (например: qwen2.5-coder:7b)."),
    ],
    parameters: Annotated[
        str,
        typer.Option(
            "-p",
            "--params",
            hidden=True,
            help="Размер / число параметров (необязательно; определяется из тега после ':').",
        ),
    ] = "",
    url: Annotated[
        str,
        typer.Option(
            "-u",
            "--url",
            hidden=True,
            help="Свой OpenAI-совместимый URL Ollama (необязательно).",
        ),
    ] = "",
    comment: Annotated[
        str,
        typer.Option("-c", "--comment", hidden=True, help="Необязательный комментарий к модели."),
    ] = "",
    activate: Annotated[
        bool,
        typer.Option("--use", help="Сразу сделать эту модель активной."),
    ] = False,
    project: Annotated[
        bool,
        typer.Option(
            "--project",
            hidden=True,
            help="Сохранить в реестр проекта (.code-reviewer/) вместо глобального.",
        ),
    ] = False,
    root_option: RootOption = None,
) -> None:
    """Добавить локальную модель для резервного режима Ollama."""
    root = resolve_root(root_option)
    store_path = _target_store_path(root, project)
    added, entry, is_active = add_local_model(
        store_path,
        name,
        parameters,
        base_url=url,
        comment=comment,
        activate=activate,
    )
    if project:
        _maybe_gitignore(root, store_path)

    verb = "Добавлена" if added else "Обновлена"
    active_note = " [green](активна)[/green]" if is_active else ""
    console.print(
        f"[green]{verb} локальная модель:[/green] {_s(entry.name)}"
        f"{_format_params_suffix(entry.parameters)}{active_note}"
    )
    console.print(f"[dim]Реестр: {_s(store_path)}[/dim]")


@models_app.command("list")
@cli_command
def models_list(
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Вывод списка локальных моделей в JSON."),
    ] = False,
    project: Annotated[
        bool,
        typer.Option(
            "--project",
            hidden=True,
            help="Показать реестр текущего проекта (.code-reviewer/).",
        ),
    ] = False,
    root_option: RootOption = None,
) -> None:
    """Показать добавленные локальные модели и текущую активную модель."""
    root = resolve_root(root_option)
    config = Config.load(root)
    store_path = _target_store_path(root, project)
    store = load_local_models(store_path)

    if as_json:
        typer.echo(
            local_models_json(
                store,
                store_path=store_path,
                default_url=config.llm.ollama_url,
            )
        )
        return

    print_local_models(
        store,
        store_path=store_path,
        default_url=config.llm.ollama_url,
    )


@models_app.command("use")
@cli_command
def models_use(
    target: Annotated[
        str,
        typer.Argument(help="Имя модели или её номер из `models list` (начиная с 1)."),
    ],
    project: Annotated[
        bool,
        typer.Option("--project", hidden=True, help="Переключить модель в реестре проекта."),
    ] = False,
    root_option: RootOption = None,
) -> None:
    """Переключить активную локальную модель (по имени или номеру)."""
    root = resolve_root(root_option)
    store_path = _target_store_path(root, project)
    selected = select_local_model(store_path, target)
    console.print(
        f"[green]Активная локальная модель:[/green] {_s(selected.name)}"
        f"{_format_params_suffix(selected.parameters)}"
    )


@models_app.command("remove")
@cli_command
def models_remove(
    target: Annotated[
        str,
        typer.Argument(help="Имя модели или её номер из `models list` (начиная с 1)."),
    ],
    project: Annotated[
        bool,
        typer.Option("--project", hidden=True, help="Удалить модель из реестра проекта."),
    ] = False,
    root_option: RootOption = None,
) -> None:
    """Удалить локальную модель из реестра."""
    root = resolve_root(root_option)
    store_path = _target_store_path(root, project)
    removed, new_active = remove_local_model(store_path, target)
    console.print(
        f"[green]Модель удалена:[/green] {_s(removed.name)}"
        f"{_format_params_suffix(removed.parameters)}"
    )
    if new_active:
        console.print(f"[dim]Текущая активная модель: {_s(new_active)}[/dim]")


@models_app.command("clear")
@cli_command
def models_clear(
    project: Annotated[
        bool,
        typer.Option("--project", hidden=True, help="Очистить реестр текущего проекта."),
    ] = False,
    root_option: RootOption = None,
) -> None:
    """Удалить файл реестра локальных моделей."""
    root = resolve_root(root_option)
    store_path = _target_store_path(root, project)
    existed, removed = clear_local_models(store_path)
    if not existed:
        console.print("[dim]Реестр локальных моделей не найден — удалять нечего.[/dim]")
        return
    console.print(f"[green]Удалено моделей:[/green] {removed} ({_s(store_path)})")


@models_app.command("ollama", hidden=True)
@cli_command
def models_ollama(
    url: Annotated[
        str,
        typer.Option("-u", "--url", help="Адрес сервера Ollama (по умолчанию из config.toml)."),
    ] = "",
    root_option: RootOption = None,
) -> None:
    """Показать модели, уже загруженные на локальном сервере Ollama."""
    root = resolve_root(root_option)
    config = Config.load(root)
    effective_url = url.strip() or config.llm.ollama_url
    installed = list_ollama_installed_models(effective_url)
    if not installed:
        console.print("[yellow]В локальной Ollama пока нет загруженных моделей.[/yellow]")
        console.print("[dim]Скачайте модель: ollama pull qwen2.5-coder:7b[/dim]")
        return

    table = Table(title="Модели в локальной Ollama", header_style="bold")
    table.add_column("Модель", no_wrap=True)
    table.add_column("Параметры", justify="right", no_wrap=True)
    for model_name, param_size in installed:
        table.add_row(_s(model_name), _s(param_size) or "—")

    console.print()
    console.print(table)
    console.print(
        "[dim]Добавить в code-reviewer: code-reviewer models add <модель>[/dim]"
    )
    console.print()
