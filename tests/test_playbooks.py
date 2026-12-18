"""Playbook configuration, CLI, TUI and connector execution."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from pathlib import Path

import pytest
import yaml

from commandbook import cli
from commandbook.commands.registry import CommandRegistry
from commandbook.config.loader import ConfigError, parse_config
from commandbook.connectors import manager
from commandbook.connectors.models import shell_from_name
from commandbook.connectors.parser import parse_connector_command
from commandbook.shell.detect import BASH_QUOTERS, Shell
from commandbook.tui import app as app_module
from commandbook.tui.app import CommandbookApp
from commandbook.tui.screens.high_severity_confirm import HighSeverityConfirmScreen
from commandbook.tui.screens.placeholder_form import PlaceholderFormScreen


@pytest.fixture
def data():
    return yaml.safe_load("""
connectors:
  remote:
    command: ssh host
groups:
  - name: First
    cwd: /first
    commands:
      - id: first
        name: First step
        template: 'echo ${message} ${count}[[ --verbose${verbose}]]'
        placeholders:
          - {name: count, type: int, default: 2}
          - {name: verbose, type: checkbox}
  - name: Second
    cwd: /second
    commands:
      - id: second
        name: Second step
        severity: high
        nocache: true
        template: 'echo ${text} ${suffix}'
        shells:
          posix: 'printf %s ${text} ${suffix}'
        placeholders:
          - {name: text, type: int}
playbooks:
  - id: combined
    name: Combined steps
    description: Run both steps
    placeholders:
      - {name: value, type: string, positional: true}
      - {name: verbose, type: checkbox}
    steps:
      - command: first
        values:
          message: '${value}'
          verbose: '${verbose}'
      - command: second
        values:
          text: '${value}'
          suffix: done
""")


@pytest.fixture
def configured(data, monkeypatch):
    config = parse_config(data)
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "detect_shell", lambda _: Shell("bash", "bash", ("-c",), BASH_QUOTERS))
    return config


def test_playbook_is_registered_and_inherits_safety(configured, capsys):
    registry = CommandRegistry(configured)
    entry = registry.search("combined")[0]
    assert entry.group.name == "Playbooks"
    assert entry.command.severity == "high"
    assert entry.command.nocache
    assert [step.command.id for step in entry.command.steps] == ["first", "second"]
    assert cli.main(["-c", "unused.yaml", "run", "--available"]) == 0
    assert "combined\t[playbook] Run both steps" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli.main(["-c", "unused.yaml", "run", "combined", "--help"])
    assert exc.value.code == 0
    assert "1. first\n  2. second" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("steps", "error"),
    [
        ([], "non-empty"),
        ([{"command": "combined"}], "unknown shell command"),
        ([{"command": "missing"}], "unknown shell command"),
        ([{"command": "first"}], "missing required placeholder"),
        ([{"command": "first", "values": {"other": "x"}}], "unknown placeholder"),
        ([{"command": "first", "values": {"message": "${missing}"}}], "unknown playbook input"),
        (
            [{"command": "first", "values": {"message": "prefix-${value}"}}],
            "single input reference",
        ),
    ],
)
def test_invalid_playbook_steps(data, steps, error):
    data["playbooks"][0]["steps"] = steps
    with pytest.raises(ConfigError, match=error):
        parse_config(data)


def test_playbook_id_cannot_duplicate_command(data):
    data["playbooks"][0]["id"] = "first"
    with pytest.raises(ConfigError, match="Duplicate command id"):
        parse_config(data)


@pytest.mark.parametrize(("first_code", "second_code"), [(0, 0), (7, 0), (0, 5)])
def test_cli_runs_steps_in_order_and_stops_on_failure(
    configured, monkeypatch, first_code, second_code
):
    calls = []

    def run(shell, command, *, cwd):
        calls.append((command, cwd))
        return first_code if len(calls) == 1 else second_code

    monkeypatch.setattr(cli, "run_command", run)
    assert cli.main(
        ["-c", "unused.yaml", "run", "--no-interactive", "combined", "03", "--verbose"]
    ) == (first_code or second_code)
    expected = [("echo 03 2 --verbose", "/first")]
    if first_code == 0:
        expected.append(("echo 3 done", "/second"))
    assert calls == expected


def test_invalid_step_values_stop_before_that_step(configured, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli, "run_command", lambda _, command, **kwargs: calls.append(command) or 0)
    assert cli.main(["-c", "unused.yaml", "run", "--no-interactive", "combined", "invalid"]) == 1
    assert calls == ["echo invalid 2"]
    assert "step 2/2 (second), text: Not an integer" in capsys.readouterr().err


def test_later_step_can_use_file_created_by_earlier_step(data, monkeypatch, tmp_path):
    output = tmp_path / "output.txt"
    data["groups"][1]["commands"][0]["placeholders"][0]["type"] = "file"
    data["playbooks"][0]["steps"][1]["values"]["text"] = str(output)
    config = parse_config(data)
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "detect_shell", lambda _: Shell("bash", "bash", ("-c",), BASH_QUOTERS))
    calls = []

    def run(shell, command, *, cwd):
        calls.append(command)
        if len(calls) == 1:
            assert not output.exists()
            output.write_text("created", encoding="utf-8")
        else:
            assert str(output.resolve()) in command
        return 0

    monkeypatch.setattr(cli, "run_command", run)
    assert cli.main(["-c", "unused.yaml", "run", "--no-interactive", "combined", "3"]) == 0
    assert len(calls) == 2


def test_playbook_confirmation_precedes_any_step(configured, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda: "no")
    monkeypatch.setattr(cli, "run_command", lambda *args, **kwargs: pytest.fail("ran a step"))
    assert cli.main(["-c", "unused.yaml", "run", "combined", "03"]) == 1


def test_unstarted_playbook_keeps_next_command_connector_selected():
    connection = manager.ConnectionManager()
    connector = parse_connector_command("ssh host")
    connection.select(connector)
    with connection.batch():
        pass
    assert connection.connector is connector


@pytest.mark.parametrize("first_code", [0, 5])
def test_playbook_reuses_next_command_connection(configured, monkeypatch, first_code):
    events = []
    shell = shell_from_name("bash")

    class Session:
        def __init__(self, connector, *, interactive, output):
            assert not interactive
            assert output is None
            assert connector.argv == ("ssh", "host")
            self.alive = False
            self.shell = shell
            events.append("open")

        def start(self):
            self.alive = True
            return self.shell

        def run(self, command, *, cwd, timeout):
            assert timeout is None
            events.append((command, cwd))
            return first_code if len(events) == 2 else 0

        def close(self):
            self.alive = False
            events.append("close")

    monkeypatch.setattr(manager, "PtySession", Session)
    assert (
        cli.main(
            ["-c", "unused.yaml", "--connect", "remote", "run", "--no-interactive", "combined", "3"]
        )
        == first_code
    )
    expected = ["open", ("echo 3 2", "/first")]
    if first_code == 0:
        expected.append(("printf %s 3 done", "/second"))
    expected.append("close")
    assert events == expected


def test_tui_collects_inputs_once_and_confirms_whole_playbook(configured, monkeypatch):
    calls = []
    monkeypatch.setattr(app_module, "load_config", lambda _: configured)
    monkeypatch.setattr(app_module, "detect_shell", cli.detect_shell)
    monkeypatch.setattr("builtins.input", lambda _: "")

    def run(shell, command, *, cwd):
        calls.append(command)
        return 0 if len(calls) == 1 else 5

    monkeypatch.setattr(app_module, "run_command", run)

    async def scenario():
        app = CommandbookApp(config_path=Path("unused.yaml"))
        monkeypatch.setattr(app, "suspend", nullcontext)
        async with app.run_test() as pilot:
            entry = app.registry.search("combined")[0]
            app._launch(entry)
            await pilot.pause()
            form = app.screen
            assert isinstance(form, PlaceholderFormScreen)
            form._inputs["value"].value = "03"
            form._inputs["value"].focus()
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, HighSeverityConfirmScreen)
            assert not calls
            await pilot.click("#confirm-run")
            await pilot.pause()
            assert calls == ["echo 03 2", "echo 3 done"]
            assert not isinstance(app.screen, PlaceholderFormScreen)

    asyncio.run(scenario())
