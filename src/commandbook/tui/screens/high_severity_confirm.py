"""Confirmation shown immediately before a high-severity command runs."""

from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from commandbook.commands.registry import CommandEntry


class HighSeverityConfirmScreen(ModalScreen[bool]):
    """Require an explicit confirmation for a potentially destructive command."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, entry: CommandEntry) -> None:
        super().__init__()
        self.entry = entry

    def compose(self) -> ComposeResult:
        command = self.entry.command
        kind = "playbook" if command.steps else "command"
        with VerticalScroll(id="high-severity-confirm"):
            yield Static(f"HIGH-RISK {kind.upper()}", id="confirm-level")
            yield Static(escape(command.name), id="confirm-title")
            if command.description:
                yield Static(escape(command.description), id="confirm-description")
            if command.steps:
                yield Static(
                    "\n".join(
                        f"{escape(step.command.id)} (severity: {step.command.severity})"
                        for step in command.steps
                    )
                )
            yield Static(
                f"Are you sure you want to run this {kind}? "
                "It may make destructive or irreversible changes.",
                id="confirm-warning",
            )
            with Horizontal(id="confirm-buttons"):
                yield Button("Run anyway", id="confirm-run", variant="error")
                yield Button("Cancel", id="confirm-cancel", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#confirm-cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-run")

    def action_cancel(self) -> None:
        self.dismiss(False)
