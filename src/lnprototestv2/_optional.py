"""Helpers for optional adapter dependencies."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType


class MissingOptionalDependencyError(ImportError):
    """Raised when an optional extra is required for an adapter."""

    def __init__(self, module_name: str, extra: str, original: ImportError) -> None:
        self.module_name = module_name
        self.extra = extra
        self.original = original
        super().__init__(
            f"{module_name!r} is required for this adapter; install "
            f"`lnprototestv2[{extra}]`"
        )


MissingOptionalDependency = MissingOptionalDependencyError


def import_optional(module_name: str, *, extra: str) -> ModuleType:
    """Import an optional module and raise an actionable error on failure."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise MissingOptionalDependencyError(module_name, extra, exc) from exc
