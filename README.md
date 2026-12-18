# Commandbook

A console registry of CLI/shell commands with placeholders, fuzzy search, and
connectors for local shells, SSH hosts, and Docker containers.

Commandbook reads a hand-written YAML or TOML file, asks for placeholder values,
assembles a safely quoted command, and runs it in the local or selected connected
shell. YAML is the preferred configuration format.

## Install (development)

```sh
uv sync
```

Connector sessions require a POSIX PTY and are supported on Linux, macOS, and WSL.
Local execution remains available on Windows.

## Run

```sh
# Explicit YAML config
uv run python -m commandbook --config examples/commandbook.yaml

# Start with a configured connector alias
uv run python -m commandbook --connect production

# Start a persistent connector from a full command
uv run python -m commandbook --connect "ssh deploy@example.com" --persistent

# Use the default config search
uv run python -m commandbook
```

Without `--config`, each directory is searched in this order:

1. `./commandbook.yaml`, `./commandbook.yml`, `./commandbook.toml`;
2. `~/commandbook.yaml`, `~/commandbook.yml`, `~/commandbook.toml`.

The first file found wins. TOML remains supported for backward compatibility.

### Direct CLI execution

Use `run` to execute a configured command by its ID:

```sh
commandbook --config examples/commandbook.yaml run --available
commandbook --config examples/commandbook.yaml run docker-build --help
commandbook --config examples/commandbook.yaml run docker-build my-image .
commandbook --connect production run git-log 10
commandbook run --no-interactive git-log 10
```

Command-specific help is generated from the configuration, including the command
description, placeholder types, defaults, and required arguments. `--available`
lists command IDs with their descriptions (or names when no description is set).

Placeholders are named options by default, using their exact names as `--name VALUE`.
Checkboxes accept `--name` and `--no-name`. The option `--help` is reserved for
command help; a placeholder named `help` is exposed as `--param-help`.
Set `positional: true` to accept a value without an option name:

```yaml
placeholders:
  - name: tag
    type: string
    positional: true
  - name: context
    type: directory
    default: .
    positional: true
```

With this configuration, `commandbook run docker-build my-image .`
passes `my-image` to `tag` and `.` to `context`. Positional placeholders follow declaration order;
required positionals must precede optional positionals and those with defaults.
Use `--` before positional values beginning with `-`, or `--name=VALUE` for named
values beginning with `-`. Commandbook options such as `--config` and `--connect`
precede `run`; `--no-interactive` precedes the command ID.

CLI execution uses configured defaults, validates supplied values, and returns the
command's exit code. High-severity commands require confirmation unless
`--no-interactive` is set. This option also disables Commandbook's connector
authentication and host-key prompts; connections requiring them fail with an error.
The executed command can still read terminal input. CLI execution uses no form cache.
Each connected CLI invocation closes its connection on completion, including aliases
configured as persistent.

### Validate a configuration

```sh
commandbook --config examples/commandbook.yaml validate
commandbook --config examples/commandbook.toml validate
commandbook validate
```

`validate` loads the configuration using the same parser as the TUI and CLI,
checking syntax and supported configuration fields and references. Without an explicit
path it uses the standard config search. It prints a success message and returns
exit code 0, or reports a configuration error and returns 1. No commands or
connectors are started. Runtime placeholder values and target-shell execution
are checked when commands run.

### MCP server (stdio)

Start the MCP server to expose registered commands and playbooks as tools to a
local MCP client. The client's working directory and Commandbook's config search
rules apply, so prefer an absolute config path in client settings.

```sh
commandbook --config examples/commandbook.yaml mcp
commandbook --config examples/commandbook.yaml --connect production mcp
commandbook --config examples/commandbook.yaml mcp --allow-high --timeout 600
```

For example, configure an MCP client with the following stdio server definition:

```json
{
  "mcpServers": {
    "commandbook": {
      "command": "commandbook",
      "args": ["--config", "/absolute/path/commandbook.yaml", "mcp"]
    }
  }
}
```

Tool names match command and playbook IDs when those IDs contain 1–64 ASCII letters,
digits, underscores, or hyphens. Other IDs get a deterministic compatible name.
Each tool advertises its placeholders as JSON Schema properties, using integer,
number, boolean, or string types. Preset choices are exposed as strings. Omit an
optional argument to use the configured default or empty value. Use JSON text for
JSON placeholders. Arguments are still validated by Commandbook.

The built-in `validate_config` tool validates a complete YAML or TOML document
passed as text, including unsaved edits. For example, call it with
`{"format": "yaml", "content": "groups: []"}`. The `format` property accepts `yaml`
or `toml`. It checks the document without running commands, opening a connector,
or replacing the server's active configuration. It returns `exit_code: 0` for a
valid configuration, or `exit_code: 1` and an `error` message for an invalid one.
If a configured tool already has that name, the validator uses the next available
numbered name (`validate_config_2`, etc.). Discover its actual name via MCP tool listing.

Results contain `exit_code`, `stdout`, and `stderr`; failed execution returns an MCP
tool error with captured output and an `error` message when applicable. A missing
exit code means the command could not finish normally. Local command stdin is
closed. Each step has a 300-second timeout, adjustable with `--timeout`.
Output is decoded as UTF-8 with replacement for invalid bytes. A timeout ends
the shell process or connector session; independently launched processes may survive.

`--connect` selects one connector for all tool calls. Persistent connectors retain
their shell state across calls, and ephemeral connectors are reopened for every
call. Playbook steps share their connection. Calls are executed sequentially on
the server. Connector PTY output combines stdout and stderr into `stdout`.
Interactive authentication and remote host-key confirmation are unavailable in
MCP mode. Connector sessions still require a POSIX PTY.

High-severity commands and playbooks are omitted unless the server is started with
`--allow-high`. Use a trusted configuration. Tools run with Commandbook's operating
system permissions, and `bare` or `escape: false` placeholders allow raw shell syntax.

## Configuration

A minimal YAML configuration:

```yaml
settings:
  shell: auto

groups:
  - name: Docker
    commands:
      - id: docker-build
        name: Build image
        template: 'docker build -t ${tag} ${context}'
        placeholders:
          - name: tag
            label: Image tag
            type: string
            positional: true
          - name: context
            label: Build context
            type: directory
            default: .
            positional: true
```

See [examples/commandbook.yaml](examples/commandbook.yaml) for a full YAML example.
The previous [TOML example](examples/commandbook.toml) is kept as a compatibility
reference.

### Top-level sections

| Key | Meaning |
| --- | --- |
| `settings` | Global settings. `shell`: `auto`, `bash`, `cmd`, or `powershell`. |
| `variables.groups` | Named reusable value presets. |
| `connectors` | Named shell, SSH, or Docker connector aliases. |
| `groups` | Command groups with their commands and placeholders. |
| `playbooks` | Named sequences of registered commands with shared inputs. |

### Command fields

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Unique command id across the configuration. |
| `name` | yes | Human-readable searchable name. |
| `description` | no | Longer searchable description. |
| `tags` | no | Searchable tags, e.g. `[build, image]`. |
| `severity` | no | `none` (default), `medium`, or `high`; `high` requires confirmation. |
| `nocache` | no | Disable persistent form values for this command; defaults to `false`. |
| `template` | yes* | Default command template. |
| `shells` | no | Per-shell/dialect templates: `bash`, `sh`, `dash`, `zsh`, `ksh`, `powershell`, `cmd`, `posix`, `default`. |
| `cwd` | no | Local cwd without a connector; remote cwd with a connector. |
| `cwd_from` | no | A `file`/`directory` placeholder used as cwd. |

\* A command needs `template` or at least `shells.default`.

### Placeholder fields

| Field | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Referenced as `${name}` in a template. |
| `type` | yes | One of the supported placeholder types below. |
| `label` | no | Form label; defaults to `name`. |
| `description` | no | Hint shown below the field. |
| `optional` | no | Allow an empty value; defaults to `false`. |
| `positional` | no | Accept a positional CLI argument; defaults to `false`. Checkboxes use named flags. |
| `pattern` | for `regex` | Full-match regular expression. |
| `default` | no | Pre-filled value. |
| `escape` | no | Shell-escape before substitution; defaults to `true`. |
| `quote_style` | no | `auto`, `single`, `double`, or `backtick`. |
| `strip_quotes` | no | Remove one typed layer of surrounding quotes. |

| Type | Accepts / validates |
| --- | --- |
| `string` | Any text. |
| `bare` | Trusted raw shell syntax without escaping. |
| `int`, `float` | Numeric values. |
| `date` | `YYYY-MM-DD`. |
| `json` | Valid JSON. |
| `regex` | Text fully matching `pattern`. |
| `email`, `phone` | Email address or phone number. |
| `file`, `directory` | Existing local paths; treated as remote paths under a connector. |
| `checkbox` | Optional yes/no gate for an optional segment. |

## Playbooks

A playbook runs registered commands in order, stopping at the first failure.
It has its own ID, name, optional description, tags, severity, and placeholders.
The examples include `git-summary`, which runs `git-status` and `git-log`:

```yaml
playbooks:
  - id: git-summary
    name: Repository summary
    placeholders:
      - name: limit
        type: int
        positional: true
        default: 10
    steps:
      - command: git-status
      - command: git-log
        values:
          limit: '${limit}'
```

```sh
commandbook --config examples/commandbook.yaml run git-summary 5
commandbook --config examples/commandbook.yaml run git-summary --help
```

Playbooks appear in CLI `--available` and in the TUI's Playbooks group.
Their inputs are collected once. Each step's `command` references a registered
shell command by ID, and `values` maps its placeholder names to scalar literals
or a single `${input}` reference to a declared playbook placeholder.
Unspecified step parameters use the command's defaults or optional values.
Required parameters without defaults need explicit bindings. Nested playbooks
are unsupported. The command IDs and playbook IDs share one namespace.

Each step validates its bound inputs immediately before it runs, so a later step
can use a file produced by an earlier one. Declare a playbook input as `string`
when its file or directory will be created during the playbook. The commands retain
their configured working directories, quoting rules and shell templates. A selected
connector stays open for the entire playbook. Next-command connectors close afterwards.
Local steps run in separate shell processes, inheriting the invocation's working
directory unless the command or its group specifies one.

A playbook uses the highest severity of its own configuration and its steps. It
requires confirmation once if that severity is `high`. It also inherits `nocache: true`
from any step. You can disable caching explicitly on the playbook itself. On failure, the TUI
returns to the command list and CLI returns the failed step's exit code.

## Connectors

Connectors may be selected at startup with `--connect` or from the TUI with
<kbd>Ctrl</kbd>+<kbd>S</kbd>. The CLI value is resolved as an exact configured alias
first, then as a full connector command.

```yaml
connectors:
  workstation-shell:
    command: /usr/bin/bash
    persistent: true

  production:
    command: ssh production
    persistent: true

  backend:
    command: docker compose exec backend
    persistent: false
    cwd: ~/projects/service

  worker:
    command: docker exec worker /bin/sh
    persistent: false
```

Connector fields:

| Field | Required | Meaning |
| --- | --- | --- |
| `command` | yes | Shell path, full `ssh`, `docker exec`, or `docker compose exec` command. |
| `persistent` | no | Keep one shell and its state between commands; defaults to `false`. |
| `cwd` | no | Local directory used to start the connector command. |

Commandbook handles Docker interactive/TTY flags itself. A Docker shell is optional;
when omitted it probes `bash`, `zsh`, `sh`, then `pwsh`. SSH host aliases work through
the user's normal OpenSSH configuration.

Supported connected shell dialects are POSIX (`bash`, `sh`/`dash`, `zsh`, `ksh`)
and PowerShell. Shell detection controls placeholder quoting and template selection:

```yaml
groups:
  - name: Files
    commands:
      - id: list
        name: List files
        shells:
          posix: ls -la
          powershell: Get-ChildItem
          default: ls
```

An ephemeral connector selected in the TUI is used for the next command only. A
persistent connector preserves cwd, exported environment variables, and other shell
state. Its status appears in the bottom bar; press <kbd>Ctrl</kbd>+<kbd>D</kbd> to
disconnect. Connection errors never fall back to local execution automatically.

`command.cwd` and group `cwd` are remote paths while connected. `connector.cwd` is
always local and is useful for locating a Compose project.

## Template syntax

### Substitution — `${name}`

Values are escaped for the detected target shell:

```yaml
template: 'echo ${message}'
```

Entering `hello world` produces `echo 'hello world'` in a POSIX shell.

### Optional segments — `[[ … ]]`

An optional segment is retained only when every placeholder inside is present:

```yaml
template: 'docker build -t ${tag}[[ -f ${dockerfile}]] ${context}'
```

- With `dockerfile`: `docker build -t img -f Dockerfile .`
- Without it: `docker build -t img .`

A checkbox can gate a segment:

```yaml
template: 'git log[[ --oneline${short}]]'
```

### Current working directory — `$cwd` / `${cwd}`

```yaml
template: 'ls ${cwd}/logs'
```

Working directory precedence is `cwd_from`, command `cwd`, group `cwd`, then the
inherited local/connected shell directory.

## Escaping and presets

Use `bare` only for trusted shell fragments such as flags, globs, and pipes:

```yaml
placeholders:
  - name: extra_args
    label: Extra arguments (inserted raw)
    type: bare
    optional: true
```

Named variables turn matching placeholders into dropdowns:

```yaml
variables:
  groups:
    aws:
      region: [us-east-1, eu-west-1]

groups:
  - name: AWS
    variables: aws
    commands:
      - id: aws-ec2-list
        name: List EC2 instances
        template: 'aws ec2 describe-instances --region ${region}'
        placeholders:
          - name: region
            type: string
```

Undeclared `${name}` references become required `string` placeholders automatically.

## Form value cache and retries

Commandbook remembers form fields that you edit and restores them the next time the
same command is opened, including after restarting the application. Values are stored
locally in `~/.commandbook_cache`.

Configured placeholder `default` values are not written merely because a form is
opened or submitted. Once you edit a field, its submitted value becomes cacheable even
if you change it back to the configured default.

Set `nocache: true` on a command when its form values should neither be loaded from nor
written to the persistent cache:

```yaml
groups:
  - name: Secrets
    commands:
      - id: one-time-login
        name: One-time login
        nocache: true
        template: 'login --token ${token}'
```

When a command returns a non-zero exit code, its form opens again with the values from
that attempt so they can be corrected and retried. These temporary retry values work
even with `nocache: true`; they are not persistent-cache reads.

## Navigation

| Key | Action |
| --- | --- |
| type in search | Fuzzy-filter the current commands/groups. |
| <kbd>Ctrl</kbd>+<kbd>G</kbd> | Toggle all-commands and groups views. |
| <kbd>Ctrl</kbd>+<kbd>F</kbd> or <kbd>/</kbd> | Focus search. |
| <kbd>Ctrl</kbd>+<kbd>S</kbd> | Select Local, an alias, or a custom connector. |
| <kbd>Ctrl</kbd>+<kbd>D</kbd> | Disconnect a persistent connector. |
| <kbd>↑</kbd> / <kbd>↓</kbd> | Move through results or form fields. |
| <kbd>Enter</kbd> | Open/submit the selected item or form. |
| <kbd>Esc</kbd> | Cancel a form or navigate back. |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | Quit. |

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pyright src
uv run pytest
```
