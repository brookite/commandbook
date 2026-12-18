"""Expose configured commands and playbooks as MCP tools."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from typing import Any

import anyio
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaError
from mcp import types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server

from commandbook.commands.builder import Value
from commandbook.commands.execution import render_step, run_sequence
from commandbook.commands.registry import CommandEntry
from commandbook.config.loader import ConfigError, parse_config_text
from commandbook.config.models import Config
from commandbook.connectors import ConnectionManager, ConnectorError, ResolvedConnector
from commandbook.placeholders.types import ValidationError, validate_placeholder
from commandbook.shell.detect import ShellNotFoundError, detect_shell
from commandbook.variables.store import VariableStore

_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "exit_code": {"type": ["integer", "null"]},
        "stdout": {"type": "string"},
        "stderr": {"type": "string"},
        "error": {"type": "string"},
    },
    "required": ["exit_code", "stdout", "stderr"],
}


def _tool_name(command_id: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", command_id):
        return command_id
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", command_id)[:47]
    return f"{slug}_{hashlib.sha256(command_id.encode()).hexdigest()[:16]}"


def _tool(entry: CommandEntry, store: VariableStore) -> types.Tool:
    command = entry.command
    properties: dict[str, Any] = {}
    required = []
    for ph in command.placeholders:
        presets = store.values_for(entry.group.variables, ph.name)
        field: dict[str, Any] = {
            "type": {"int": "integer", "float": "number", "checkbox": "boolean"}.get(
                ph.type, "string"
            ),
        }
        description = [ph.label or ph.name, ph.description, f"Type: {ph.type}."]
        if ph.default is not None:
            description.append(f"Default: {ph.default}.")
        if ph.pattern:
            description.append(f"Must fully match {ph.pattern}.")
        if not ph.escape:
            description.append("Inserted into the shell without escaping. Trusted input only.")
        if presets and ph.type != "checkbox":
            field.update(type="string", enum=presets)
        field["description"] = " ".join(filter(None, description))
        properties[ph.name] = field
        if not ph.optional and ph.default is None and ph.type != "checkbox":
            required.append(ph.name)

    description = [command.name, command.description, f"Severity: {command.severity}."]
    if command.steps:
        description.append("Runs in order: " + ", ".join(step.command.id for step in command.steps))
    return types.Tool(
        name=_tool_name(command.id),
        title=command.name,
        description="\n".join(filter(None, description)),
        input_schema={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        output_schema=_OUTPUT_SCHEMA,
    )


def _result(
    code: int | None, stdout: str = "", stderr: str = "", error: str | None = None
) -> types.CallToolResult:
    data: dict[str, Any] = {"exit_code": code, "stdout": stdout, "stderr": stderr}
    if error is not None:
        data["error"] = error
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structured_content=data,
        is_error=code != 0,
    )


def create_server(
    config: Config,
    *,
    connector: ResolvedConnector | None = None,
    allow_high: bool = False,
    timeout: float = 300,
) -> Server[None]:
    """Build the tool registry once and own the selected connector for the server lifetime."""
    store = VariableStore(config.variable_groups)
    entries: dict[str, CommandEntry] = {}
    tools: dict[str, types.Tool] = {}
    for group, command in config.iter_commands():
        if command.severity == "high" and not allow_high:
            continue
        entry = CommandEntry(group, command)
        tool = _tool(entry, store)
        if tool.name in tools:
            raise ConfigError(f"Duplicate MCP tool name for command {command.id!r}")
        entries[tool.name] = entry
        tools[tool.name] = tool

    validation_name = "validate_config"
    suffix = 2
    while validation_name in tools:
        validation_name = f"validate_config_{suffix}"
        suffix += 1
    tools[validation_name] = types.Tool(
        name=validation_name,
        title="Validate Commandbook config",
        description="Validate YAML or TOML configuration text without executing commands.",
        input_schema={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Complete configuration text."},
                "format": {"type": "string", "enum": ["yaml", "toml"]},
            },
            "required": ["content", "format"],
            "additionalProperties": False,
        },
        output_schema=_OUTPUT_SCHEMA,
    )

    remote_output = bytearray()
    connection = ConnectionManager(interactive=False, output=remote_output.extend)
    lock = anyio.Lock()

    def execute(entry: CommandEntry, arguments: dict[str, Any]) -> types.CallToolResult:
        stdout: list[str] = []
        stderr: list[str] = []
        remote_output.clear()

        def result(code: int | None, error: str | None = None) -> types.CallToolResult:
            captured = (
                remote_output.decode("utf-8", errors="replace") if connector else "".join(stdout)
            )
            return _result(code, captured, "".join(stderr), error)

        try:
            values = {}
            for ph in entry.command.placeholders:
                try:
                    raw = arguments.get(ph.name)
                    if ph.type == "int" and isinstance(raw, float):
                        raw = int(raw)
                    values[ph.name] = validate_placeholder(
                        ph,
                        raw,
                        search_dirs=entry.group.search_dirs,
                        remote=connector is not None,
                        presets=store.values_for(entry.group.variables, ph.name),
                    )
                except ValidationError as exc:
                    raise ValidationError(f"{ph.name}: {exc}") from exc

            if connector is not None:
                if connection.connector is None:
                    connection.select(connector)

                def run_connected(step: CommandEntry, bound: dict[str, Value]) -> int:
                    rendered, cwd = render_step(step, bound, connection.prepare())
                    return connection.run(rendered, cwd=cwd, timeout=timeout)

                with connection.batch() if entry.command.steps else nullcontext():
                    return result(run_sequence(entry, values, store, run_connected, remote=True))

            shell = detect_shell(config.settings.shell)

            def run_local(step: CommandEntry, bound: dict[str, Value]) -> int:
                rendered, cwd = render_step(step, bound, shell)
                completed = subprocess.run(
                    shell.build_argv(rendered),
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    check=False,
                )
                stdout.append(completed.stdout)
                stderr.append(completed.stderr)
                return completed.returncode

            return result(run_sequence(entry, values, store, run_local))
        except subprocess.TimeoutExpired as exc:
            stdout.append((exc.output or b"").decode("utf-8", errors="replace"))
            stderr.append((exc.stderr or b"").decode("utf-8", errors="replace"))
            return result(None, f"Command timed out after {timeout}s")
        except ConnectorError as exc:
            connection.disconnect()
            return result(None, str(exc))
        except (ValidationError, ShellNotFoundError, OSError, KeyError, ValueError) as exc:
            return result(None, str(exc))
        finally:
            if connector is not None and not connector.persistent:
                connection.disconnect()

    async def list_tools(
        _ctx: ServerRequestContext[None], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(tools.values()))

    async def call_tool(
        _ctx: ServerRequestContext[None], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        tool = tools.get(params.name)
        if tool is None:
            return _result(None, error=f"Unknown or disabled tool {params.name!r}")
        arguments = params.arguments or {}
        try:
            Draft202012Validator(tool.input_schema).validate(arguments)
        except SchemaError as exc:
            return _result(None, error=exc.message)
        async with lock:
            if params.name == validation_name:
                try:
                    await anyio.to_thread.run_sync(
                        parse_config_text, arguments["content"], "." + arguments["format"]
                    )
                except ConfigError as exc:
                    return _result(1, error=str(exc))
                return _result(0, stdout="Valid config")
            return await anyio.to_thread.run_sync(execute, entries[params.name], arguments)

    @asynccontextmanager
    async def lifespan(_server: Server[None]) -> AsyncIterator[None]:
        try:
            yield
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(connection.disconnect)

    return Server(
        "commandbook",
        lifespan=lifespan,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def serve(
    config: Config,
    *,
    connector: ResolvedConnector | None = None,
    allow_high: bool = False,
    timeout: float = 300,
) -> None:
    async def run() -> None:
        server = create_server(config, connector=connector, allow_high=allow_high, timeout=timeout)
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    anyio.run(run)
