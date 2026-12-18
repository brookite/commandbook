---
name: commandbook
description: Use Commandbook to discover and run registered shell commands and playbooks via its CLI or MCP tools, author and validate YAML command catalogs, or configure and use local, SSH, and Docker connectors.
---

# Commandbook

Commandbook is a registry of reusable shell commands with typed placeholders, optional template segments, playbooks, and target-shell connectors.

## Choose the workflow

- To find or execute existing commands, read [execution.md](references/execution.md). Discover connected Commandbook MCP tools first when available. Otherwise use the CLI; it supports noninteractive execution and generated argument help.
- To create or edit a command catalog, read [configuration.md](references/configuration.md). Prefer YAML. Use the existing catalog and its conventions when editing, and validate the resulting file through Commandbook.
- To select a remote or container target, define a connector alias, or maintain shell state, read [connectors.md](references/connectors.md) alongside the relevant execution or configuration reference.

## Working with a catalog

1. Determine the intended configuration and execution target from the request and existing project files or connected MCP server. An explicit config path takes priority. Otherwise Commandbook checks the current directory and then the user's home directory for `commandbook.yaml`, `commandbook.yml`, and `commandbook.toml`, in that order within each directory.
2. Discover actual command IDs and parameter schemas using MCP tool discovery or `commandbook run --available` and `commandbook run ID --help`. Consult the catalog for command templates, playbook steps, severity, working directories, and connector aliases when needed. Use the existing registered command when it meets the request.
3. Supply typed inputs according to the discovered interface. Keep shell quoting enabled for data; reserve raw shell fragments for trusted syntax. Select a connector explicitly when the operation targets another environment.
4. Execute when authorized by the user's request. Check the exit status and output, including failed playbook steps, and report the outcome. A failed remote connection must never trigger execution on the local machine. Account for completed steps before retrying a partially executed playbook.

When editing a catalog, preserve existing commands and IDs unless the requested change requires otherwise. Choose meaningful descriptions, constrained placeholders, appropriate severity, and `nocache: true` for commands collecting secrets. Validate with `commandbook --config PATH validate` or the built-in MCP `validate_config` tool without executing the catalog.

The repository's `README.md`, `examples/commandbook.yaml`, and implementation under `src/commandbook/` are additional sources when working in a Commandbook checkout. Check the installed version's CLI help and MCP schemas if they differ from these references.
