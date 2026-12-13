"""Корневое приложение CLI (точки входа `code-reviewer` и `cr`)."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import Annotated, Any

import typer
import typer.completion
import typer.core
import typer.rich_utils
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .. import __version__
from ..core.errors import AppError
from ..render.console import _s, err_console
from .check_cmd import check_command, mark_reviewed_command
from .eval_cmd import demo_command, eval_command
from .init_cmd import init_command, status_command
from .keys_cmd import keys_app
from .map_cmd import map_app
from .models_cmd import models_app
from .ops_cmd import (
    cache_command,
    config_app,
    doctor_command,
    history_command,
    install_hook_command,
)


def _configure_russian_typer() -> None:
    """Перевести стандартные панели и встроенные опции Typer/Click на русский язык."""
    typer.completion.completion_init()

    typer.rich_utils.OPTIONS_PANEL_TITLE = "Опции"
    typer.rich_utils.COMMANDS_PANEL_TITLE = "Команды"
    typer.rich_utils.ARGUMENTS_PANEL_TITLE = "Аргументы"
    typer.rich_utils.ERRORS_PANEL_TITLE = "Ошибка"
    typer.rich_utils.DEFAULT_STRING = "[по умолчанию: {}]"
    typer.rich_utils.ENVVAR_STRING = "[переменная окружения: {}]"
    typer.rich_utils.REQUIRED_LONG_STRING = "[обязательно]"
    typer.rich_utils.DEPRECATED_STRING = "(устарело) "
    typer.rich_utils.ABORTED_TEXT = "Отменено."
    typer.rich_utils.RICH_HELP = "Используйте [blue]'{command_path} {help_option}'[/] для справки."

    base_cmd: Any = typer.core.TyperCommand.__mro__[1]
    if getattr(base_cmd, "_cr_ru_help_patched", False):
        return

    orig_get_help_option = base_cmd.get_help_option

    def _ru_get_help_option(self: Any, ctx: Any) -> Any:
        opt = orig_get_help_option(self, ctx)
        if opt is not None:
            opt.help = "Показать справку и выйти."
        return opt

    base_cmd.get_help_option = _ru_get_help_option
    base_cmd._cr_ru_help_patched = True


_configure_russian_typer()


def _format_option_label(param: typer.core.TyperOption, ctx: Any) -> str:
    opts = sorted(param.opts, key=lambda opt: (opt.startswith("--"), opt))
    base = ", ".join(opts)
    if not param.is_flag:
        type_str = param.display_type_rich(ctx=ctx)
        if type_str:
            return f"[green]{_s(base)}[/green] [dim]{_s(type_str)}[/dim]"
    return f"[green]{_s(base)}[/green]"


def _format_cmd_label(prefix: str, cmd: Any) -> str:
    args: list[str] = []
    for param in cmd.params:
        if isinstance(param, typer.core.TyperArgument) and not getattr(param, "hidden", False):
            raw = str(getattr(param, "display_name_raw", param.name or "")).upper()
            args.append(raw if param.required else f"[{raw}]")
    label = f"[bold cyan]{_s(prefix)}[/bold cyan]"
    if args:
        label += " " + " ".join(f"[yellow]{_s(arg)}[/yellow]" for arg in args)
    return label


def _visible_options(cmd: Any) -> list[typer.core.TyperOption]:
    return [
        param
        for param in cmd.params
        if isinstance(param, typer.core.TyperOption)
        and not getattr(param, "hidden", False)
        and not any(opt in ("-h", "--help") for opt in param.opts)
    ]


def _append_command_rows(
    rows: list[tuple[str, str]],
    prefix: str,
    cmd: Any,
    ctx: Any,
) -> None:
    rows.append((_format_cmd_label(prefix, cmd), _s((cmd.help or "").strip())))
    for opt in _visible_options(cmd):
        rows.append(
            (
                f"  {_format_option_label(opt, ctx)}",
                f"[dim]{_s((opt.help or '').strip())}[/dim]",
            )
        )


def _build_panel(title: str, rows: list[tuple[str, str]]) -> Panel:
    table = Table.grid(padding=(0, 2), expand=True)
    table.add_column(no_wrap=True, min_width=24)
    table.add_column(ratio=1, overflow="fold")
    for left, right in rows:
        table.add_row(left, right)
    return Panel(table, title=title, title_align="left", border_style="dim")


class _FullHelpGroup(typer.core.TyperGroup):
    """Корневая группа CLI с выводом всех команд, подкоманд и их опций в `cr --help`."""

    def format_help(self, ctx: Any, formatter: Any) -> None:
        del formatter
        out = Console(highlight=False)
        out.print()
        out.print(f"[bold]Usage:[/bold] {_s(ctx.command_path)} [OPTIONS] COMMAND [ARGS]...")
        if self.help:
            out.print(f"\n{_s(self.help.strip())}\n")

        root_rows = [
            (_format_option_label(param, ctx), _s((param.help or "").strip()))
            for param in self.get_params(ctx)
            if isinstance(param, typer.core.TyperOption) and not getattr(param, "hidden", False)
        ]
        if root_rows:
            out.print(_build_panel("Опции", root_rows))

        leaf_cmds: list[tuple[str, Any]] = []
        group_cmds: list[tuple[str, typer.core.TyperGroup]] = []
        for name in self.list_commands(ctx):
            cmd = self.get_command(ctx, name)
            if cmd is None or cmd.hidden:
                continue
            if isinstance(cmd, typer.core.TyperGroup):
                group_cmds.append((name, cmd))
            else:
                leaf_cmds.append((name, cmd))

        if leaf_cmds:
            leaf_rows: list[tuple[str, str]] = []
            for name, cmd in leaf_cmds:
                _append_command_rows(leaf_rows, name, cmd, ctx)
            out.print(_build_panel("Команды", leaf_rows))

        for gname, gcmd in group_cmds:
            sub_rows: list[tuple[str, str]] = []
            for sname in gcmd.list_commands(ctx):
                scmd = gcmd.get_command(ctx, sname)
                if scmd is None or scmd.hidden:
                    continue
                _append_command_rows(sub_rows, f"{gname} {sname}", scmd, ctx)
            if sub_rows:
                ghelp = (gcmd.help or "").strip()
                title = (
                    f"[bold]{_s(gname)}[/bold] — {_s(ghelp)}"
                    if ghelp
                    else f"[bold]{_s(gname)}[/bold]"
                )
                out.print(_build_panel(title, sub_rows))


app = typer.Typer(
    name="code-reviewer",
    cls=_FullHelpGroup,
    help="Локальный AI код-ревьюер с картой репозитория и графом зависимостей.",
    no_args_is_help=True,
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"code-reviewer, version {__version__}")
        raise typer.Exit()


_SUPPORTED_COMPLETION_SHELLS = frozenset({"bash", "zsh", "fish", "powershell", "pwsh"})


def _detect_completion_shell() -> str | None:
    detected = typer.completion._get_shell_name()
    if detected in _SUPPORTED_COMPLETION_SHELLS:
        return str(detected)
    env_shell = Path(os.environ.get("SHELL", "")).name.lower()
    if env_shell in _SUPPORTED_COMPLETION_SHELLS:
        return env_shell
    return None


def _install_completion_callback(ctx: typer.Context, value: bool) -> None:
    if not value or ctx.resilient_parsing:
        return
    prog_name = ctx.find_root().info_name or "code-reviewer"
    complete_var = f"_{prog_name.replace('-', '_').upper()}_COMPLETE"
    shell, path = typer.completion.install(
        shell=_detect_completion_shell(),
        prog_name=prog_name,
        complete_var=complete_var,
    )
    typer.secho(f"Автодополнение для {shell} установлено в {path}", fg="green")
    typer.echo("Изменения вступят в силу после перезапуска терминала.")
    raise typer.Exit()


def _show_completion_callback(
    ctx: typer.Context,
    param: typer.CallbackParam,
    value: bool,
) -> None:
    typer.completion.show_callback(ctx, param, value)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "-v",
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Показать версию программы и выйти.",
        ),
    ] = False,
    version_alias: Annotated[
        bool,
        typer.Option(
            "-V",
            callback=_version_callback,
            is_eager=True,
            hidden=True,
        ),
    ] = False,
    install_completion: Annotated[
        bool,
        typer.Option(
            "--install-completion",
            callback=_install_completion_callback,
            is_eager=True,
            hidden=True,
            help="Установить автодополнение команд для текущей оболочки.",
        ),
    ] = False,
    show_completion: Annotated[
        bool,
        typer.Option(
            "--show-completion",
            callback=_show_completion_callback,
            is_eager=True,
            hidden=True,
            help=(
                "Показать скрипт автодополнения для текущей оболочки "
                "(для просмотра или ручной настройки)."
            ),
        ),
    ] = False,
) -> None:
    """Локальный AI код-ревьюер с картой репозитория."""
    del version, version_alias, install_completion, show_completion


app.command("init")(init_command)
app.command("status")(status_command)
app.command("check")(check_command)
app.command("mark-reviewed", hidden=True)(mark_reviewed_command)
app.command("demo")(demo_command)
app.command("eval", hidden=True)(eval_command)
app.command("history", hidden=True)(history_command)
app.command("cache", hidden=True)(cache_command)
app.command("install-hook", hidden=True)(install_hook_command)
app.command("doctor")(doctor_command)

app.add_typer(map_app, name="map")
app.add_typer(config_app, name="config", hidden=True)
app.add_typer(keys_app, name="keys")
app.add_typer(models_app, name="models")


def _ensure_utf8_stdio() -> None:
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def run() -> None:
    """Точка входа для консольных скриптов `code-reviewer` и `cr`."""
    _ensure_utf8_stdio()
    try:
        app()
    except AppError as exc:
        err_console.print(f"[red]Ошибка:[/red] {_s(exc)}")
        raise SystemExit(2) from exc
