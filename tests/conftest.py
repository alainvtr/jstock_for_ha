"""Charge les modules purs de l'intégration sans importer Home Assistant."""

import importlib
import sys
import types
from pathlib import Path

import pytest

PKG = "jstock_core"
SRC = Path(__file__).resolve().parents[1] / "custom_components" / "jstock"

if PKG not in sys.modules:
    package = types.ModuleType(PKG)
    package.__path__ = [str(SRC)]
    sys.modules[PKG] = package

parser = importlib.import_module(f"{PKG}.jstock_parser")
portfolio = importlib.import_module(f"{PKG}.portfolio")

FIXTURE = Path(__file__).parent / "fixtures" / "portefeuille_exemple"


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURE
