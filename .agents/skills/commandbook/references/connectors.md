# Connectors and execution targets

Connectors let the same registered commands and playbooks execute in an alternative local shell, on an SSH host, or inside a running Docker container or Compose service. The Commandbook process must run on Linux, macOS, or WSL with a POSIX PTY (`pexpect`). Native Windows supports local execution and local MCP tools only. Use Commandbook installed inside WSL when a connector is needed on Windows and WSL is available, with paths and tooling appropriate to that environment.

## Configure and select

Connector aliases are top-level YAML mapping entries:

```yaml
connectors:
  local-bash:
    command: /usr/bin/bash
    persistent: true
  staging:
    command: ssh deploy@staging.example.com
    persistent: false
  postgres-container:
    command: docker exec postgres /bin/sh
  backend-service:
    command: docker compose exec backend
    cwd: /home/user/projects/service
```

Replace the sample targets with actual environment values. Each alias requires a `command` string and accepts `persistent` (boolean, default `false`) and `cwd` (optional local directory). The command is parsed as an argument list with POSIX quoting. Use a shell executable/path, `ssh` with host/options, `docker exec CONTAINER [SHELL]`, or `docker compose exec SERVICE [SHELL]`. Docker connector commands may end in a supported shell, and Commandbook handles interactive/TTY flags. If omitted, it probes `bash`, `zsh`, `sh`, then `pwsh` inside the target. Commands such as `docker run`, arbitrary shell pipelines, and `cmd.exe` are unsupported as connectors.

Select an exact configured alias or pass a full connector command:

```sh
commandbook --config ./commandbook.yaml --connect staging run git-summary --repo /srv/app
commandbook --config ./commandbook.yaml --connect 'docker exec backend /bin/sh' run git-status --repo /app
commandbook --config ./commandbook.yaml --connect staging mcp
commandbook --config ./commandbook.yaml --connect 'ssh staging' --persistent mcp
```

An alias resolves before a raw connector command. For MCP, the connector is selected when the server starts, and every exposed command targets that connector. The tool schema has no built-in per-call connector parameter. When several targets are needed, use separate MCP instances or CLI invocations with explicit targets.

## Know the two working directories

- `connector.cwd` locates the local connector process (e.g. the Compose project). It is resolved on the machine running Commandbook, even for an SSH host or container.
- Group/command `cwd` and `cwd_from` locate the command on the connected target. File and directory placeholder values are passed as remote path strings without local existence checks. Use paths appropriate to the target, preferably explicit absolute paths for remote operations. Connector shell detection determines the template and its quoting, independently of local `settings.shell`.

Supported target shells are Bash, sh/dash, zsh, ksh, and PowerShell. Use `shells` overrides if commands differ by target dialect (see [configuration.md](configuration.md)).

## Session lifetime

| Interface | Session behavior |
| --- | --- |
| CLI `run` | One invocation (including all playbook steps), then disconnects regardless of `persistent`. |
| MCP | Ephemeral connectors reopen per tool call. Persistent connectors retain shell state between calls on that server until disconnection or server shutdown. |
| TUI | An ephemeral connector serves the next execution only. A persistent connector stays selected until `Ctrl+D`, replacement, or exit. |

Use `persistent: true` on an alias or global `--persistent` with a raw `--connect` for MCP/TUI when state must survive calls. A playbook shares its connection regardless of persistence. Avoid assuming that a persistent session starts in a fresh directory or with fresh environment variables. Explicit command/group cwd is applied around that command and the previous location is restored. Commands using `cd` in the inherited shell directory can change the session's cwd for subsequent connected steps. Reconnect for a fresh environment when needed.

## Authentication and failure handling

Check that SSH or Docker is available in the Commandbook host environment and the intended target is reachable. SSH aliases use normal OpenSSH configuration. For unattended operations, arrange normal verified host keys and noninteractive authentication through the user's existing SSH setup. MCP and `run --no-interactive` cannot answer host-key/password/passphrase prompts. Use an interactive authorized CLI/TUI session when human authentication is needed. A CLI run intended to read terminal input needs a real terminal.

Use a registered read-only operation to establish target identity or check its working directory when necessary. Confirm the target and command effects before running state-changing operations. A connector error fails the requested operation; keep the target explicit during recovery, and never retry by silently dropping `--connect`. For MCP PTY calls, stdout and stderr are combined. Check timeout or connection errors for possible partial effects on the target before reconnecting or retrying.
