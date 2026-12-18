"""CLI entry point: run a configured command or launch the TUI."""

from __future__ import annotations

import argparse
import math
import sys
from contextlib import nullcontext
from pathlib import Path

from commandbook.commands.execution import render_step, run_sequence
from commandbook.commands.registry import CommandEntry
from commandbook.config.loader import ConfigError, default_config_path, load_config
from commandbook.config.models import Command, Group
from commandbook.connectors import ConnectionManager, ConnectorError, resolve_connector
from commandbook.placeholders.types import ValidationError, validate_placeholder
from commandbook.shell.detect import ShellNotFoundError, detect_shell
from commandbook.shell.runner import run_command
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
    modes = parser.add_subparsers(dest="mode")
    run = modes.add_parser(
        "run",
        help="Run a configured command or playbook without the TUI.",
        description="Run a configured command or playbook without the TUI.",
        usage="%(prog)s [--no-interactive] ID [ARGS ...]\n       %(prog)s --available",
        allow_abbrev=False,
    )
    run.add_argument("--available", action="store_true", help="List command and playbook IDs.")
    run.add_argument("--no-interactive", action="store_true", help="Suppress Commandbook prompts.")
    run.add_argument("command_args", nargs=argparse.REMAINDER, metavar="ID [ARGS ...]")
    modes.add_parser("validate", help="Validate a YAML or TOML config without running commands.")
    mcp = modes.add_parser("mcp", help="Serve configured commands and playbooks over MCP stdio.")
    mcp.add_argument("--allow-high", action="store_true", help="Expose high-severity tools.")
    mcp.add_argument("--timeout", type=float, default=300, help="Step timeout in seconds (300).")
    return parser


def _command_parser(command: Command, presets: dict[str, list[str]]) -> argparse.ArgumentParser:
    steps = "\n".join(
        f"  {number}. {step.command.id}" for number, step in enumerate(command.steps, 1)
    )
    parser = argparse.ArgumentParser(
        prog=f"commandbook run {command.id}",
        description="\n".join(filter(None, (command.name, command.description))),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"Steps:\n{steps}" if steps else None,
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
    command: Command, group: Group, store: VariableStore, argv: list[str], *, remote: bool
) -> dict[str, str | bool]:
    presets = {ph.name: store.values_for(group.variables, ph.name) for ph in command.placeholders}
    parser = _command_parser(command, presets)
    raw_values = vars(parser.parse_intermixed_args(argv))
    values: dict[str, str | bool] = {}
    for placeholder in command.placeholders:
        name = placeholder.name
        try:
            values[name] = validate_placeholder(
                placeholder,
                raw_values[name],
                search_dirs=group.search_dirs,
                remote=remote,
                presets=presets[name],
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
            if command.steps:
                description = f"[playbook] {description}"
            print(f"{command.id}\t{description}")
        return 0

    command_id, *argv = command_args
    selected = next((entry for entry in config.iter_commands() if entry[1].id == command_id), None)
    if selected is None:
        parser.error(f"Unknown command {command_id!r}; use run --available")
    group, command = selected
    entry = CommandEntry(group, command)
    store = VariableStore(config.variable_groups)

    values = _parse_values(command, group, store, argv, remote=args.connect is not None)
    if command.severity == "high" and not args.no_interactive:
        kind = "PLAYBOOK" if command.steps else "COMMAND"
        print(f"HIGH-RISK {kind}: {command.name}", file=sys.stderr)
        if command.description:
            print(command.description, file=sys.stderr)
        for step in command.steps:
            print(f"  {step.command.id} (severity: {step.command.severity})", file=sys.stderr)
        print("Run this command? [y/N] ", end="", file=sys.stderr, flush=True)
        try:
            confirmed = input().strip().lower() in ("y", "yes")
        except EOFError:
            confirmed = False
        if not confirmed:
            print("Cancelled.", file=sys.stderr)
            return 1

    if args.connect is not None:
        connection = ConnectionManager(interactive=not args.no_interactive)

        def run_connected_step(step: CommandEntry, bound: dict[str, str | bool]) -> int:
            shell = connection.prepare()
            rendered, cwd = render_step(step, bound, shell)
            return connection.run(rendered, cwd=cwd)

        try:
            connection.select(resolve_connector(args.connect, config.connectors))
            with connection.batch() if command.steps else nullcontext():
                return run_sequence(entry, values, store, run_connected_step, remote=True)
        finally:
            connection.disconnect()
    shell = detect_shell(config.settings.shell)

    def run_local_step(step: CommandEntry, bound: dict[str, str | bool]) -> int:
        rendered, cwd = render_step(step, bound, shell)
        return run_command(shell, rendered, cwd=cwd)

    return run_sequence(entry, values, store, run_local_step)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.persistent and not args.connect:
        parser.error("--persistent requires --connect")
    if args.mode in ("run", "mcp", "validate"):
        try:
            if args.mode == "run":
                return _run(args, parser)
            if args.mode == "mcp" and (not math.isfinite(args.timeout) or args.timeout <= 0):
                parser.error("--timeout must be a positive finite number")
            path = args.config or default_config_path()
            if path is None:
                raise ConfigError(
                    "No config found. Pass --config or add a default configuration file."
                )
            config = load_config(path)
            if args.mode == "validate":
                print(f"Valid config: {path}")
                return 0

            from commandbook.mcp.server import serve

            connector = (
                resolve_connector(
                    args.connect, config.connectors, persistent_override=args.persistent
                )
                if args.connect is not None
                else None
            )
            serve(config, connector=connector, allow_high=args.allow_high, timeout=args.timeout)
            return 0
        except (
            ConfigError,
            ConnectorError,
            ShellNotFoundError,
            ValidationError,
            OSError,
            KeyError,
        ) as exc:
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
