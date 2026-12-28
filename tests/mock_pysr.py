"""
Run SymbolFit without the PySR search: the candidate functions PySR would return are given
directly, by mocking `parse_pysr_equ` and passing a stand-in for the PySR configuration.
The parameterization, the LMFIT re-optimization and everything after it run as in a real fit.
"""

import os

import pandas as pd

import symbolfit.symbolfit as sf


class FakePySR:
    """Stand-in for the PySR configuration: SymbolFit.fit() only calls set_params() and fit()."""

    def __init__(self):
        self.params = {}

    def set_params(self, **kwargs):
        self.params.update(kwargs)
        return self

    def fit(self, X, y, weights=None):
        # SymbolFit.fit() reads the run directory that PySR creates.
        os.makedirs(os.path.join(self.params["output_directory"], "run"), exist_ok=True)
        return self


def mock_pysr_output(monkeypatch, equations):
    """Make every PySR search in SymbolFit.fit() return `equations` (functions of x0, x1, ...)."""

    pysr_output = pd.DataFrame(
        {
            "PySR equation": equations,
            "Complexity": list(range(1, len(equations) + 1)),
            "PySR loss": [0.0] * len(equations),
        }
    )
    monkeypatch.setattr(sf, "parse_pysr_equ", lambda pysr_dir, x: pysr_output.copy())
