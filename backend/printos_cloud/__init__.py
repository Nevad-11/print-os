"""PRINT OS Cloud: accounts, organisations, workspaces and Bridges around the PRINT OS engine.

The workshop itself (stock, prints, maintenance…) is the engine's own code (`printos`), run for one workspace at a
time on PostgreSQL. This package only adds what a shared service needs. See docs/saas/architecture.md.
"""
from pathlib import Path

from printos.core.i18n import add_translations

add_translations(Path(__file__).parent / "i18n")
