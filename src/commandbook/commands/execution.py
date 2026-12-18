"""Prepare command invocations and execute playbook steps in order."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

from commandbook.commands.builder import RenderSpec, Value, build_command, referenced_names
from commandbook.commands.registry import CommandEntry
from commandbook.connectors.models import DetectedShell
from commandbook.placeholders.types import ValidationError, validate_placeholder
from commandbook.shell.detect import Shell
from commandbook.shell.runner import resolve_cwd
from commandbook.variables.store import VariableStore


def render_step(
    entry: CommandEntry, values: dict[str, Value], shell: Shell | DetectedShell
) -> tuple[str, str | None]:
    """Resolve the step's shell template, quoting and working directory."""
    command = entry.command
    cwd = resolve_cwd(command, entry.group, values)
    remote = isinstance(shell, DetectedShell)
    template = command.template_for(shell.name, shell.dialect if remote else None)
    specs = {
        ph.name: RenderSpec(
            escape=ph.escape, quote_style=ph.quote_style, strip_quotes=ph.strip_quotes
        )
        for ph in command.placeholders
    }
    rendered = build_command(
        template,
        values,
        quote_as=shell.quote_as,
        cwd=(cwd or ".") if remote else os.getcwd(),
        specs=specs,
    )
    return rendered, cwd


def run_sequence(
    entry: CommandEntry,
    values: dict[str, Value],
    store: VariableStore | None,
    run_step: Callable[[CommandEntry, dict[str, Value]], int],
    *,
    remote: bool = False,
) -> int:
    """Run an entry, binding each playbook step immediately before execution."""
    if not entry.command.steps:
        return run_step(entry, values)

    for number, step in enumerate(entry.command.steps, 1):
        label = f"{entry.command.id}, step {number}/{len(entry.command.steps)} ({step.command.id})"
        bound: dict[str, Value] = {}
        for ph in step.command.placeholders:
            raw = step.values.get(ph.name)
            refs = referenced_names(raw) if isinstance(raw, str) else []
            if refs:
                raw = values[refs[0]]
            try:
                bound[ph.name] = validate_placeholder(
                    ph,
                    raw,
                    search_dirs=step.group.search_dirs,
                    remote=remote,
                    presets=store.values_for(step.group.variables, ph.name) if store else (),
                )
            except ValidationError as exc:
                raise ValidationError(f"{label}, {ph.name}: {exc}") from exc
        print(f"[Commandbook] {label}", file=sys.stderr, flush=True)
        code = run_step(CommandEntry(step.group, step.command), bound)
        if code != 0:
            print(f"[Commandbook] {label} failed with code {code}", file=sys.stderr)
            return code
    return 0
