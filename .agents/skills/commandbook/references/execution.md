# CLI and MCP execution

## Find the CLI

Use the installed `commandbook` executable and check `commandbook --help`. In a Commandbook checkout, `uv run commandbook --help` or `uv run python -m commandbook --help` uses the project's environment. An existing Python environment with Commandbook installed can also run `python -m commandbook` directly. Development setup uses `uv sync` from the repository root.

Use a known config path for each operation. Paths with spaces need quoting in the invocation shell.

## Discover and run

```sh
commandbook --config ./commandbook.yaml run --available
commandbook --config ./commandbook.yaml run git-summary --help
commandbook --config ./commandbook.yaml run git-summary --repo . --limit 5
```

The first command lists command and playbook IDs with descriptions. It also loads and validates the config without running anything. The second shows generated argument help, including the step IDs for playbooks, required values, defaults, types, and preset choices. Neither opens a connector. Use the actual IDs and arguments from the selected catalog; the examples above refer to the catalog in [configuration.md](configuration.md).

- Global flags (`-c`/`--config`, `--connect`, `--persistent`) precede `run` or `mcp`.
- `run --no-interactive` precedes the command ID. It disables Commandbook's high-severity confirmation and connector authentication prompts. Use it for authorized unattended execution; it does not prevent the launched CLI command itself from reading stdin.
- Named placeholders use `--name VALUE` with the exact configured name. A placeholder named `help` uses `--param-help`.
- `positional: true` accepts a positional value, in declaration order. Put required positionals before optional ones. Use `--` before positional values beginning with `-` and `--name=VALUE` for named values beginning with `-`.
- For a checkbox, use `--name` to enable it or `--no-name` to disable it. Omission uses its default (false when unspecified).
- Omit optional inputs to use configured defaults or an empty value. Use JSON text for a `json` placeholder. CLI runs validate values and propagate the command's exit code.

For instance, an existing catalog may define `docker-build` with positional `tag` and `context`, and an optional named `dockerfile`:

```sh
commandbook --config ./commandbook.yaml run docker-build my-image . --dockerfile Dockerfile
```

Use the invoking shell's argument quoting for values with whitespace or metacharacters. Commandbook performs a second, separate quoting step when substituting values into the target shell template. Pass the original data value, avoiding added target-shell quotes.

High-severity commands and playbooks prompt for confirmation by default. Check their effects and ensure the requested operation is authorized before using noninteractive mode. CLI execution never uses the TUI form cache.

## Use MCP when available

Discover the Commandbook server's advertised tools through the active MCP client/tool search, and use the exact exposed name and input schema. The tools represent configured commands and playbooks. Their names match IDs containing 1–64 ASCII letters, digits, underscores, or hyphens; other IDs are mapped to deterministic compatible names. A host may add a server-name prefix.

The built-in `validate_config` tool accepts `format` (`yaml` or `toml`) and `content` (complete configuration text). When a configured tool already uses that name, discover the numbered validator name by its title and schema. It validates without command execution, connector access, or catalog changes. Use it for unsaved drafts or `commandbook --config PATH validate` for files.

- `int` is a JSON integer, `float` is a number, `checkbox` is a boolean, and other placeholder types are strings. Preset choices are string enums, even for numeric placeholders. A `json` value is a string containing JSON.
- Supply JSON properties named after the placeholders, including positional CLI placeholders. Omit optional properties for defaults. Extra properties are rejected.
- For example, `git-summary` from the configuration reference accepts `{"repo": ".", "limit": 5}`.
- Read `exit_code`, `stdout`, `stderr`, and any `error` from the structured result. An MCP tool error or nonzero exit code means failure. A null exit code indicates that execution could not finish normally.

The MCP server exposes one configuration and at most one connector target chosen at startup. Establish that this is the intended catalog and target before acting. The registry is built at startup, so restart or reconnect the client/server after catalog changes. Use CLI when tools are absent, stale, or configured for a different target; do not retry an uncertain execution blindly through another interface.

## Configure a stdio server

For clients that accept a standard `mcpServers` definition, use a configuration like this with the actual absolute path and available executable:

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

Adapt the structure to the specific client's MCP settings. The server uses stdio, so start it through an MCP client. The CLI `mcp` subcommand waits for protocol traffic; it does not produce an ordinary command list. A client using the repository environment can instead launch `uv` with arguments `run`, `commandbook`, followed by the Commandbook flags, with the working directory set to the checkout.

```sh
commandbook --config ./commandbook.yaml mcp
commandbook --config ./commandbook.yaml --connect staging mcp --timeout 120
```

- `--timeout` defaults to 300 seconds per step and accepts a positive finite number. A timeout ends the shell process or connector session; independently spawned processes may survive.
- `--allow-high` exposes high-severity tools, which are excluded by default. Exposing a tool permits its execution without an additional Commandbook confirmation. Use trusted configurations and enable this option only when intended.
- Local MCP commands have closed stdin, captured UTF-8 output, and separate stdout/stderr. Tool calls execute sequentially. Connected calls have combined PTY output and no interactive authentication.

## Interactive TUI

Launch `commandbook --config ./commandbook.yaml` in a real terminal if the user needs fuzzy search, interactive forms, or manual connector authentication. Type to filter, use `Ctrl+G` to switch command/group views, `Enter` to open or submit, `Esc` to cancel, `Ctrl+S` to choose a connector, `Ctrl+D` to disconnect, and `Ctrl+Q` to quit. TUI form values are cached in `~/.commandbook_cache` unless the command or playbook has `nocache: true`. Unsuccessful runs reopen the form with the attempted values for correction.
