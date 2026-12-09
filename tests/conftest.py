"""
Shared test setup.

The fast tests never run the PySR search: they give the candidate functions directly
(see test_gof.py). If PySR is not installed, a minimal stand-in module is used so that
symbolfit can still be imported, and the tests marked `slow`, which run the full PySR
search (and need Julia), are skipped.
"""

import importlib.util
import sys
import types

import matplotlib
import pytest

matplotlib.use("Agg")

PYSR_INSTALLED = importlib.util.find_spec("pysr") is not None

if not PYSR_INSTALLED:

    class PySRRegressor:
        """Stand-in so that `from pysr import PySRRegressor` works without PySR."""

        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def set_params(self, **kwargs):
            self.kwargs.update(kwargs)
            return self

    pysr = types.ModuleType("pysr")
    pysr.PySRRegressor = PySRRegressor
    sys.modules["pysr"] = pysr


def pytest_collection_modifyitems(config, items):
    if PYSR_INSTALLED:
        return

    skip_slow = pytest.mark.skip(reason="needs PySR (and Julia) installed")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip_slow)
