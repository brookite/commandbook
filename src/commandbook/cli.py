"""CLI entry point: run a configured command or launch the TUI."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from commandbook.commands.builder import RenderSpec, build_command
from commandbook.config.loader import ConfigError, default_config_path, load_config
from commandbook.config.models import Command, Config, Group
from commandbook.connectors import ConnectionManager, ConnectorError, resolve_connector
from commandbook.placeholders.types import ValidationError, validate_value
from commandbook.shell.detect import ShellNotFoundError, detect_shell
from commandbook.shell.runner import resolve_cwd, run_command
from commandbook.variables.store import VariableStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="commandbook",
        description="Registry of CLI/shell commands with placeholders and fuzzy search.",
    )
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=None,
        help="Path to a YAML/TOML config (defaults to the standard search locations).",
    )
    parser.add_argument(
        "--connect",
        default=None,
        metavar="ALIAS_OR_COMMAND",
        help="Start with a configured connector alias or a full connector command.",
    )
    parser.add_argument(
        "--persistent",
        action="store_true",
        help="Keep a raw --connect session open between commands.",
    )
    run = parser.add_subparsers(dest="mode").add_parser(
        "run",
        help="Run a configured command without the TUI.",
        description="Run a configured command without the TUI.",
        usage="%(prog)s [--no-interactive] ID [ARGS ...]\n       %(prog)s --available",
        allow_abbrev=False,
    )
    run.add_argument("--available", action="store_true", help="List available command IDs.")
    run.add_argument("--no-interactive", action="store_true", help="Suppress Commandbook prompts.")
    run.add_argument("command_args", nargs=argparse.REMAINDER, metavar="ID [ARGS ...]")
    return parser


def _command_parser(command: Command, presets: dict[str, list[str]]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"commandbook run {command.id}",
        description="\n".join(filter(None, (command.name, command.description))),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    for placeholder in command.placeholders:
        name = placeholder.name
        optional = placeholder.optional or placeholder.default is not None
        help_parts = [
            placeholder.label or name,
            placeholder.description,
            f"Type: {placeholder.type}.",
        ]
        if placeholder.default is not None:
            help_parts.append(f"Default: {placeholder.default}.")
        if presets.get(name):
            help_parts.append(f"Choices: {', '.join(presets[name])}.")
        if placeholder.type != "checkbox" and not optional:
            help_parts.append("Required.")
        # argparse interpolates percent signs in help strings.
        help_text = " ".join(filter(None, help_parts)).replace("%", "%%")
        if placeholder.positional:
            parser.add_argument(name, nargs="?" if optional else None, help=help_text)
            continue
        flag = "--param-help" if name == "help" else f"--{name}"
        if placeholder.type == "checkbox":
            parser.add_argument(
                flag, dest=name, action=argparse.BooleanOptionalAction, help=help_text
            )
        else:
            parser.add_argument(
                flag,
                dest=name,
                required=not optional,
                metavar=placeholder.type.upper(),
                help=help_text,
            )
    return parser


def _parse_values(
    command: Command, group: Group, config: Config, argv: list[str], *, remote: bool
) -> dict[str, str | bool]:
    store = VariableStore(config.variable_groups)
    presets = {ph.name: store.values_for(group.variables, ph.name) for ph in command.placeholders}
    parser = _command_parser(command, presets)
    raw_values = vars(parser.parse_intermixed_args(argv))
    values: dict[str, str | bool] = {}
    for placeholder in command.placeholders:
        name = placeholder.name
        raw = raw_values[name]
        if raw is None:
            raw = placeholder.default
        try:
            if placeholder.type == "checkbox":
                values[name] = validate_value("checkbox", raw if raw is not None else False)
                continue
            if raw is None or not raw.strip():
                if not placeholder.optional:
                    raise ValidationError("required")
                values[name] = ""
                continue
            raw = raw.strip()
            if presets[name] and raw not in presets[name]:
                raise ValidationError(f"expected one of {', '.join(presets[name])}")
            validation_type = (
                "string"
                if remote and placeholder.type in ("file", "directory")
                else placeholder.type
            )
            values[name] = validate_value(
                validation_type, raw, pattern=placeholder.pattern, search_dirs=group.search_dirs
            )
        except ValidationError as exc:
            parser.error(f"{name}: {exc}")
    return values


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    command_args = args.command_args
    if command_args[:1] == ["--"]:
        command_args = command_args[1:]
    if args.available and command_args:
        parser.error("--available cannot be used with a command ID")
    if not args.available and not command_args:
        parser.error("run requires a command ID or --available")
    path = args.config or default_config_path()
    if path is None:
        raise ConfigError("No config found. Pass --config or add a default configuration file.")
    config = load_config(path)
    if args.available:
        for _, command in config.iter_commands():
            description = (command.description.strip() or command.name).splitlines()[0]
            print(f"{command.id}\t{description}")
        return 0

    command_id, *argv = command_args
    selected = next((entry for entry in config.iter_commands() if entry[1].id == command_id), None)
    if selected is None:
        parser.error(f"Unknown command {command_id!r}; use run --available")
    group, command = selected

    values = _parse_values(command, group, config, argv, remote=args.connect is not None)
    if command.severity == "high" and not args.no_interactive:
        print(f"HIGH-RISK COMMAND: {command.name}", file=sys.stderr)
        if command.description:
            print(command.description, file=sys.stderr)
        print("Run this command? [y/N] ", end="", file=sys.stderr, flush=True)
        try:
            confirmed = input().strip().lower() in ("y", "yes")
        except EOFError:
            confirmed = False
        if not confirmed:
            print("Cancelled.", file=sys.stderr)
            return 1

    cwd = resolve_cwd(command, group, values)
    specs = {
        ph.name: RenderSpec(
            escape=ph.escape, quote_style=ph.quote_style, strip_quotes=ph.strip_quotes
        )
        for ph in command.placeholders
    }
    if args.connect is not None:
        connection = ConnectionManager(interactive=not args.no_interactive)
        try:
            connection.select(resolve_connector(args.connect, config.connectors))
            shell = connection.prepare()
            template = command.template_for(shell.name, shell.dialect)
            rendered = build_command(
                template, values, quote_as=shell.quote_as, cwd=cwd or ".", specs=specs
            )
            return connection.run(rendered, cwd=cwd)
        finally:
            connection.disconnect()
    shell = detect_shell(config.settings.shell)
    template = command.template_for(shell.name)
    rendered = build_command(
        template, values, quote_as=shell.quote_as, cwd=os.getcwd(), specs=specs
    )
    return run_command(shell, rendered, cwd=cwd)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.persistent and not args.connect:
        parser.error("--persistent requires --connect")
    if args.mode == "run":
        try:
            return _run(args, parser)
        except (ConfigError, ConnectorError, ShellNotFoundError, OSError, KeyError) as exc:
            print(f"Commandbook: {exc}", file=sys.stderr)
            return 1
        except EOFError:
            print("Commandbook: interactive input ended unexpectedly", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 130

    # Import lazily so that --help does not pull in Textual.
    from commandbook.tui.app import CommandbookApp

    app = CommandbookApp(
        config_path=args.config,
        initial_connector=args.connect,
        initial_persistent=args.persistent,
    )
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
