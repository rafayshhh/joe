"""Shared types for actions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from joe.core.config import Config


@dataclass(frozen=True)
class ActionContext:
    """Everything an action is allowed to reach for."""

    config: Config


@dataclass
class ActionResult:
    """Outcome of an action, rendered by the UI."""

    ok: bool
    message: str
    files: list[Path] = field(default_factory=list)
    plan: object | None = None

    @classmethod
    def success(
        cls,
        message: str,
        files: list[Path] | None = None,
        plan: object | None = None,
    ) -> ActionResult:
        return cls(True, message, files or [], plan=plan)

    @classmethod
    def failure(cls, message: str) -> ActionResult:
        return cls(False, message, [])


class Action(Protocol):
    """Callable signature every action module must expose as `run`."""

    def __call__(self, argument: str, ctx: ActionContext) -> ActionResult: ...


ActionFn = Callable[[str, ActionContext], ActionResult]
