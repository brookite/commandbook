"""CLI argument contract tests."""

from __future__ import annotations

import pytest
import yaml

from commandbook import cli
from commandbook.cli import build_parser, main
from commandbook.connectors.models import shell_from_name
from commandbook.shell.detect import BASH_QUOTERS, Shell


def test_connect_and_persistent_arguments():
    args = build_parser().parse_args(["--connect", "ssh prod", "--persistent"])
    assert args.connect == "ssh prod"
    assert args.persistent is True


def test_config_accepts_yaml_path():
    args = build_parser().parse_args(["--config", "commandbook.yaml"])
    assert args.config.name == "commandbook.yaml"


def test_parser_still_rejects_unknown_arguments():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--unknown"])


@pytest.fixture
def config_args(tmp_path):
    config = tmp_path / "commandbook.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "connectors": {"remote": {"command": "ssh host", "persistent": True}},
                "groups": [
                    {
                        "name": "Examples",
                        "commands": [
                            {
                                "id": "example",
                                "name": "Example command",
                                "description": "A command for CLI testing",
                                "severity": "high",
                                "template": (
                                    "echo ${message} ${count}[[ --verbose${verbose}]][[ ${file}]]"
                                    "[[ ${suffix}]]"
                                ),
                                "placeholders": [
                                    {"name": "message", "type": "string", "positional": True},
                                    {"name": "count", "type": "int", "default": 2},
                                    {"name": "verbose", "type": "checkbox"},
                                    {"name": "file", "type": "file", "optional": True},
                                    {
                                        "name": "suffix",
                                        "type": "string",
                                        "positional": True,
                                        "optional": True,
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return ["--config", str(config)]


def test_available_and_command_help(config_args, capsys):
    assert main([*config_args, "run", "--available"]) == 0
    assert "example\tA command for CLI testing" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        main([*config_args, "run", "example", "--help"])
    assert exc.value.code == 0
    output = capsys.readouterr().out
    for text in ("A command for CLI testing", "message", "--count", "Default: 2", "--verbose"):
        assert text in output


@pytest.mark.parametrize(
    ("suffix", "content", "code", "message"),
    [
        ("yaml", "settings: {shell: auto}", 0, "Valid config"),
        ("toml", '[settings]\nshell = "auto"', 0, "Valid config"),
        ("yaml", "settings: [", 1, "Failed to parse config"),
        ("toml", '[settings]\nshell = "invalid"', 1, "settings.shell"),
    ],
)
def test_validate_config(tmp_path, monkeypatch, capsys, suffix, content, code, message):
    path = tmp_path / f"commandbook.{suffix}"
    path.write_text(content, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["--connect", "unused-target", "validate"]) == code
    output = capsys.readouterr()
    assert message in (output.out if code == 0 else output.err)


def test_run_renders_and_propagates_exit_code(config_args, monkeypatch):
    shell = Shell("bash", "bash", ("-c",), BASH_QUOTERS)
    monkeypatch.setattr(cli, "detect_shell", lambda _: shell)

    def run(selected_shell, command, *, cwd):
        assert selected_shell is shell
        assert command == "echo '--message value' 3 --verbose"
        assert cwd is None
        return 7

    monkeypatch.setattr(cli, "run_command", run)
    assert (
        main(
            [
                *config_args,
                "run",
                "--no-interactive",
                "example",
                "--count",
                "03",
                "--verbose",
                "--",
                "--message value",
            ]
        )
        == 7
    )


@pytest.mark.parametrize("arguments", [[], ["text", "--count", "bad"], ["text", "--unknown"]])
def test_run_rejects_invalid_arguments(config_args, arguments):
    with pytest.raises(SystemExit) as exc:
        main([*config_args, "run", "--no-interactive", "example", *arguments])
    assert exc.value.code == 2


def test_high_severity_requires_confirmation(config_args, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda: "no")
    assert main([*config_args, "run", "example", "text"]) == 1
    assert "Cancelled" in capsys.readouterr().err


def test_confirmed_run_accepts_optional_positional(config_args, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda: "yes")
    monkeypatch.setattr(cli, "detect_shell", lambda _: Shell("bash", "bash", ("-c",), BASH_QUOTERS))

    def run(shell, command, *, cwd):
        assert command == "echo text 2 suffix"
        return 0

    monkeypatch.setattr(cli, "run_command", run)
    assert main([*config_args, "run", "example", "text", "--no-verbose", "suffix"]) == 0


def test_connected_run_uses_remote_paths_and_closes_connection(config_args, monkeypatch):
    events = []

    class Connection:
        def __init__(self, *, interactive):
            assert not interactive

        def select(self, connector):
            assert connector.argv == ("ssh", "host")
            events.append("select")

        def prepare(self):
            return shell_from_name("bash")

        def run(self, command, *, cwd):
            assert command == "echo hello 2 /remote/file"
            events.append("run")
            return 5

        def disconnect(self):
            events.append("disconnect")

    monkeypatch.setattr(cli, "ConnectionManager", Connection)
    assert (
        main(
            [
                *config_args,
                "--connect",
                "remote",
                "run",
                "--no-interactive",
                "example",
                "hello",
                "--file",
                "/remote/file",
            ]
        )
        == 5
    )
    assert events == ["select", "run", "disconnect"]
