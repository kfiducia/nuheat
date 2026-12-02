"""Load the integration's HA-free modules (model, api, const) without importing Home Assistant.

The package ``__init__`` imports Home Assistant, so register a bare package object for
``mynuheat`` and let the submodules load from its directory.
"""

import importlib.machinery
import importlib.util
import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "mynuheat"

pkg = types.ModuleType("mynuheat")
pkg.__path__ = [str(PKG_DIR)]
pkg.__spec__ = importlib.machinery.ModuleSpec("mynuheat", None, is_package=True)
sys.modules.setdefault("mynuheat", pkg)
