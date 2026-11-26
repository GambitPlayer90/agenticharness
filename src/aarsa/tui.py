"""Compatibility import for the retired Textual prototype.

The maintained frontend is :mod:`aarsa.terminal` and every CLI terminal alias
routes there.  This module remains for third-party imports during the V13
migration window; it is not a second runtime entry point.
"""
from __future__ import annotations

from warnings import warn

warn("aarsa.tui is a compatibility module; use aarsa.terminal.TerminalApp",
     DeprecationWarning, stacklevel=2)

from .legacy_tui import AarsaApp, CommandInput, Inspector, ProviderScreen

__all__ = ["AarsaApp", "CommandInput", "Inspector", "ProviderScreen"]
