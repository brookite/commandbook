# YAML command catalogs

Prefer `.yaml` or `.yml`; `.toml` is also supported. Use these top-level sections as needed:

| Key | Shape and purpose |
| --- | --- |
| `settings` | Mapping with `shell` (`auto`, `bash`, `powershell`, `cmd`). |
| `variables.groups` | Mapping of preset group names to placeholder names and lists of choices. |
| `connectors` | Mapping from aliases to connector definitions. See [connectors.md](connectors.md). |
| `groups` | List of command groups, each containing a list of commands. |
| `playbooks` | List of ordered sequences of registered commands. |

## Example

This catalog defines a repository status command, a history command, and a playbook that calls both using shared arguments. It operates on an existing local Git checkout.

```yaml
settings:
  shell: auto

variables:
  groups:
    git:
      format: [oneline, short]

groups:
  - name: Git
    description: Inspect a Git repository
    tags: [git, vcs]
    variables: git
    commands:
      - id: git-status
        name: Working tree status
        template: 'git status --short'
        cwd_from: repo
        placeholders:
          - name: repo
            type: directory
            default: .

      - id: git-history
        name: Recent commits
        description: Show recent commits with an optional all-branches flag
        template: 'git log -n ${limit} --format=${format}[[ --all${all}]]'
        cwd_from: repo
        placeholders:
          - name: repo
            type: directory
            default: .
          - name: limit
            type: int
            default: 10
          - name: format
            type: string
            default: oneline
          - name: all
            type: checkbox

playbooks:
  - id: git-summary
    name: Repository summary
    description: Show working tree status and recent commits
    placeholders:
      - name: repo
        type: directory
        default: .
      - name: limit
        type: int
        default: 5
    steps:
      - command: git-status
        values:
          repo: '${repo}'
      - command: git-history
        values:
          repo: '${repo}'
          limit: '${limit}'
```

## Groups and commands

A group requires `name`. It can have `description`, `tags` (list), `cwd`, `search_dirs` (list of directories used when validating local paths), and `variables` (the name of a preset group). `commands` is a list of mappings.

A command requires `id`, `name`, and a `template` or nonempty `shells` mapping. Use unique IDs across all groups and playbooks, preferably short ASCII letters, numbers, underscores, and hyphens for straightforward CLI and MCP discovery.

| Optional command key | Meaning |
| --- | --- |
| `description`, `tags` | Searchable description and list of tags. |
| `severity` | `none` (default), `medium`, `high`. Mark dangerous operations as `high`. |
| `nocache` | Boolean, defaults to `false`. Set `true` for sensitive form inputs. |
| `shells` | Mapping of shell/dialect-specific templates. |
| `placeholders` | List of typed parameter definitions. |
| `cwd` | Working directory for the command. |
| `cwd_from` | Name of a `file` or `directory` placeholder. For a file, use its parent directory. |

Use `shells` when the underlying syntax varies across targets:

```yaml
- id: list-files
  name: List files
  shells:
    posix: ls -la
    bash: ls -la
    powershell: Get-ChildItem -Force
    cmd: dir /a
    default: ls
```

Valid shell keys are `bash`, `sh`, `dash`, `zsh`, `ksh`, `powershell`, `cmd`, `posix`, `default`. Template resolution is exact shell, connected shell dialect, `shells.default`, then `template`. Supply a suitable fallback when supporting multiple target shells. Local `shell: auto` tries Bash (including Git Bash on Windows), PowerShell, then cmd. The connector detects its own target shell.

## Templates

- `${name}` substitutes a shell-quoted argument. Keep the placeholder outside shell quotes, e.g. `git checkout ${branch}`. Quote the YAML scalar separately, commonly with single quotes (double any literal single quote in a YAML single-quoted scalar).
- `[[ ... ]]` includes a segment only if every referenced value is nonempty or a checked checkbox. Include the flag and surrounding space in the segment (e.g. `'git log[[ -n ${limit}]]'`). Checkbox placeholders substitute an empty string, so use `'git log[[ --oneline${short}]]'` for a boolean gate. Nested optional segments are unsupported.
- `${name}` references without declarations become required `string` parameters, including references in alternate shell templates. Declare parameters explicitly for meaningful types, help, defaults, and restrictions. Names should use letters, digits and underscores, preferably starting with a letter. `${cwd}` / `$cwd` is reserved for Commandbook's working-directory substitution. A shell variable written as `${HOME}` would also be interpreted as a placeholder; use appropriate target-shell variable syntax when needed.
- Use `cwd_from`, command `cwd`, group `cwd`, then the inherited directory, in that precedence order. Relative paths use the execution environment, not the config file's directory. In current releases the template's `$cwd` / `${cwd}` renders the invoking process directory for local runs, and the configured step cwd or `.` for connected runs. For paths within the selected command directory, use relative operands or explicit path placeholders.

## Placeholder definitions

Each explicit placeholder requires `name` and `type`.

| Key | Meaning |
| --- | --- |
| `label`, `description` | Human-readable parameter label and help. |
| `optional` | Boolean allowing an empty value; defaults to `false` (checkboxes are always optional). |
| `default` | Value used when the caller omits the argument. |
| `positional` | Boolean; defaults to `false`. Required positionals must precede optional/defaulted ones. Checkboxes cannot be positional. |
| `pattern` | Required for `regex`; must full-match the input. |
| `escape` | Boolean enabling quoting; defaults to `true`, always `false` for `bare`. |
| `quote_style` | `auto` (default), `single`, `double`, `backtick`. Prefer `auto` for the target shell. |
| `strip_quotes` | Boolean, defaults to `false`. Removes one matching outer quote layer before rendering. |

Supported types:

| Type | Input |
| --- | --- |
| `string` | Text. |
| `bare` | Trusted raw shell fragment. |
| `int`, `float` | Numeric text (JSON numbers in MCP, unless preset choices are used). |
| `date` | ISO date, normally `YYYY-MM-DD`. |
| `json` | String containing valid JSON. |
| `regex` | Text matching `pattern` completely. |
| `email`, `phone` | Validated email or phone text. |
| `file`, `directory` | Existing local paths; resolved against the invoking directory and then `search_dirs`. Under a connector, these are remote path strings without local existence checks. |
| `checkbox` | Boolean optional-segment gate. |

Choose `string` for paths that do not exist yet, such as output filenames. Use a preset group with a matching placeholder name to restrict choices (and provide a TUI dropdown). Use YAML booleans for flags such as `optional`, `nocache`, and `positional`; quote textual values that YAML could interpret as numbers, dates, or booleans. Keep placeholder escaping enabled for untrusted input. `bare` and `escape: false` insert shell syntax directly; cmd quoting is best-effort, so prefer a suitable safer shell and constrained arguments for sensitive commands. Do not embed secrets in defaults or expose them through command descriptions or output.

## Playbooks

A playbook requires `id`, `name`, and a nonempty `steps` list. Optional fields are `description`, `tags`, `severity`, `nocache`, and `placeholders`. It runs existing command IDs in order, validates inputs for each step immediately before execution, and stops on the first failure.

Each step specifies `command: ID` and optional `values` mapping from that command's placeholder names to scalar literals or a whole `'${input}'` reference to a declared playbook placeholder. A binding cannot concatenate text with a reference, use several references, or contain nested mappings/lists. Omitted values use the target command's defaults or optional values; required arguments without defaults need explicit bindings. Nested playbooks are unsupported.

Playbook parameters are collected once. Step templates, cwd, preset groups, and quoting come from the original commands. Playbooks inherit the highest severity and any `nocache: true` from their steps. Local steps start separate shell processes; cwd changes and environment exports in one step do not affect subsequent steps. Connected steps reuse one shell session. A later step can consume a file produced by an earlier one; its playbook input should use `string` if the path does not exist when the playbook starts. There is no output-to-input binding or automatic rollback. Check prior side effects before retrying.

## Validate and check

After saving the YAML, validate using the real loader and CLI (substitute the actual path and ID):

```sh
commandbook --config ./commandbook.yaml validate
commandbook --config ./commandbook.yaml run --available
commandbook --config ./commandbook.yaml run git-summary --help
```

The first command validates YAML/TOML syntax and configuration structure without execution. A successful validation returns 0; errors return 1 with diagnostics. For unsaved text, call the MCP `validate_config` tool with `{"format": "yaml", "content": "..."}` (or `"toml"`). It validates the supplied document without changing the catalog or opening a connector. Older installations without these dedicated interfaces can use `run --available` or call `commandbook.config.loader.load_config(path)` in Python.

When using the repository environment, prefix CLI invocations with `uv run`. The loader checks supported fields, duplicate IDs, declared types, cwd references, preset group references and playbook bindings. Unknown fields can be silently ignored, and actual value and shell validation happen at execution time. Check for misspellings and unsupported fields yourself. Listing and help alone cannot prove that the rendered command works. Smoke-test a safe invocation with representative values when appropriate.
