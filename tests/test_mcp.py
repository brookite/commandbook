"""Exercise the MCP interface with the official client over stdio."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from commandbook.config.loader import load_config, parse_config
from commandbook.connectors import manager, resolve_connector
from commandbook.connectors.models import shell_from_name
from commandbook.mcp.server import create_server


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "commandbook.yaml"
    path.write_text(
        """
settings:
  shell: auto
connectors:
  remote:
    command: ssh host
    persistent: true
groups:
  - name: Example
    commands:
      - id: echo
        name: Echo
        template: 'echo ${message} ${count}[[ extra${verbose}]]'
        placeholders:
          - name: message
            type: regex
            pattern: '[a-z]+'
          - name: count
            type: int
            default: 2
          - name: verbose
            type: checkbox
      - id: fail
        name: Fail
        template: 'exit 7'
      - id: dangerous
        name: Dangerous
        severity: high
        template: 'echo high'
playbooks:
  - id: sequence
    name: Sequence
    steps:
      - command: echo
        values:
          message: first
      - command: fail
      - command: echo
        values:
          message: last
  - id: dangerous-sequence
    name: Dangerous sequence
    steps:
      - command: dangerous
""".replace("shell: auto", "shell: cmd" if os.name == "nt" else "shell: bash"),
        encoding="utf-8",
    )
    return path


def test_stdio_tools_and_execution(config_path):
    async def verify():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "commandbook", "--config", str(config_path), "mcp"],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        )
        async with Client(params) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) == {"echo", "fail", "sequence", "validate_config"}
            schema = tools["echo"].input_schema
            assert schema["required"] == ["message"]
            assert schema["properties"]["count"]["type"] == "integer"
            assert schema["properties"]["verbose"]["type"] == "boolean"

            result = await client.call_tool("echo", {"message": "hello", "verbose": True})
            assert not result.is_error
            assert result.structured_content["exit_code"] == 0
            assert "hello 2 extra" in result.structured_content["stdout"]
            assert (await client.call_tool("echo", {"message": "123"})).is_error
            assert (await client.call_tool("echo", {"message": "hello", "extra": 1})).is_error
            assert (await client.call_tool("dangerous", {})).is_error

            result = await client.call_tool("sequence", {})
            assert result.is_error
            assert result.structured_content["exit_code"] == 7
            assert "first 2" in result.structured_content["stdout"]
            assert "last" not in result.structured_content["stdout"]

            result = await client.call_tool(
                "validate_config", {"format": "yaml", "content": "groups: []"}
            )
            assert not result.is_error
            assert result.structured_content["exit_code"] == 0

    anyio.run(verify)


def test_mcp_validate_config():
    config = parse_config(
        {
            "groups": [
                {
                    "name": "Example",
                    "commands": [
                        {
                            "id": "validate_config",
                            "name": "Existing command",
                            "template": "echo existing",
                        }
                    ],
                }
            ]
        }
    )

    async def verify():
        async with Client(create_server(config)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) == {"validate_config", "validate_config_2"}
            assert tools["validate_config"].title == "Existing command"
            for format_, content, error in (
                ("yaml", "groups: []", None),
                ("toml", '[settings]\nshell = "auto"', None),
                ("yaml", "groups: [", "Failed to parse config"),
                ("toml", "[settings", "Failed to parse config"),
                (
                    "yaml",
                    "playbooks: [{id: p, name: P, steps: [{command: missing}]}]",
                    "unknown shell command",
                ),
                ("yaml", "groups: [{name: G, search_dirs: null}]", "Invalid config"),
            ):
                result = await client.call_tool(
                    "validate_config_2", {"format": format_, "content": content}
                )
                assert bool(result.is_error) == bool(error)
                assert result.structured_content["exit_code"] == (1 if error else 0)
                if error:
                    assert error in result.structured_content["error"]
            result = await client.call_tool(
                "validate_config_2", {"format": "json", "content": "{}"}
            )
            assert result.is_error
            assert {tool.name for tool in (await client.list_tools()).tools} == set(tools)

    anyio.run(verify)


@pytest.mark.parametrize("persistent", [True, False])
def test_mcp_connector(config_path, monkeypatch, persistent):
    events = []

    class Session:
        def __init__(self, connector, *, interactive, output):
            assert not interactive
            assert connector.argv == ("ssh", "host")
            self.output = output
            self.alive = True
            self.shell = shell_from_name("bash")
            events.append("open")

        def start(self):
            return self.shell

        def run(self, command, *, cwd, timeout):
            assert timeout == 300
            events.append(command)
            self.output(f"{command}\n".encode())
            return 7 if command == "exit 7" else 0

        def close(self):
            self.alive = False
            events.append("close")

    monkeypatch.setattr(manager, "PtySession", Session)
    config = load_config(config_path)
    connector = replace(resolve_connector("remote", config.connectors), persistent=persistent)

    async def verify():
        async with Client(create_server(config, connector=connector, allow_high=True)) as client:
            assert "dangerous-sequence" in {tool.name for tool in (await client.list_tools()).tools}
            for message in ("one", "two"):
                result = await client.call_tool("echo", {"message": message})
                assert result.structured_content["stdout"] == f"echo {message} 2\n"
            result = await client.call_tool("sequence", {})
            assert result.structured_content["exit_code"] == 7
            assert result.structured_content["stdout"] == "echo first 2\nexit 7\n"

    anyio.run(verify)
    if persistent:
        assert events == ["open", "echo one 2", "echo two 2", "echo first 2", "exit 7", "close"]
    else:
        assert events == [
            "open",
            "echo one 2",
            "close",
            "open",
            "echo two 2",
            "close",
            "open",
            "echo first 2",
            "exit 7",
            "close",
        ]


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="POSIX bash required")
def test_stdio_persistent_pty(tmp_path):
    config = tmp_path / "commandbook.yaml"
    config.write_text(
        """
groups:
  - name: State
    commands:
      - id: set-state
        name: Set state
        template: 'export CB_MCP_TEST=kept'
      - id: get-state
        name: Get state
        template: 'printf "%s" "$CB_MCP_TEST"'
""",
        encoding="utf-8",
    )

    async def verify():
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "commandbook",
                "--config",
                str(config),
                "--connect",
                shutil.which("bash") or "bash",
                "--persistent",
                "mcp",
            ],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        )
        async with Client(params) as client:
            assert not (await client.call_tool("set-state", {})).is_error
            result = await client.call_tool("get-state", {})
            assert not result.is_error
            assert "kept" in result.structured_content["stdout"]

    anyio.run(verify)
