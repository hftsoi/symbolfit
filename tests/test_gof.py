"""
Fast tests of the parameter counting (NDF) and the re-optimization (ROF) status.

PySR is not run: the candidate functions it would return are given directly, by mocking
`parse_pysr_equ` and passing a stand-in for the PySR configuration. The parameterization,
the LMFIT re-optimization and everything after it run as in a real fit.
"""

import os

import numpy as np
import pandas as pd
import pytest
import scipy.stats

import symbolfit.symbolfit as sf
from symbolfit.evaluate import add_gof
from symbolfit.utils import get_param_names

# Toy dataset: y = exp(-2x) + x^2 with Gaussian noise, sigma = 0.01.
N = 60
X = np.linspace(0.0, 1.0, N)
SIGMA = np.full(N, 0.01)
Y = np.exp(-2.0 * X) + X**2 + np.random.default_rng(1).normal(0.0, SIGMA)

# Candidate functions "returned by PySR", one per ROF status (with the default max_stderr = 20%).
CANDIDATES = [
    # Three well-measured constants: all re-optimized.
    ("1.1*exp(-2.0*x0) + 0.9*x0**2", "ok", 3, 3),
    # The true offset is 0, so the fitted offset has a relative error far above 20%
    # and is held fixed; the other three constants are re-optimized.
    ("1.1*exp(-2.0*x0) + 0.9*x0**2 + 0.001", "partial_fixed", 4, 3),
    # Same offset, but it is the only constant, so no re-optimization passes.
    ("exp(-2*x0) + x0**2 + 0.001", "fallback_pysr", 1, 0),
    # Integer constants are not parameters.
    ("exp(-2*x0) + x0**2", "no_params", 0, 0),
]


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


def run_fit(monkeypatch, tmp_path, equations, **kwargs):
    """Run SymbolFit.fit() on the toy dataset, with PySR returning `equations`."""
    pysr_output = pd.DataFrame(
        {
            "PySR equation": equations,
            "Complexity": list(range(1, len(equations) + 1)),
            "PySR loss": [0.0] * len(equations),
        }
    )
    monkeypatch.setattr(sf, "parse_pysr_equ", lambda pysr_dir, x: pysr_output.copy())
    monkeypatch.chdir(tmp_path)

    model = sf.SymbolFit(
        x=list(X),
        y=list(Y),
        y_up=list(SIGMA),
        y_down=list(SIGMA),
        pysr_config=FakePySR(),
        max_complexity=None,
        input_rescale=False,
        scale_y_by=None,
        **kwargs,
    )
    model.fit()

    return model


@pytest.fixture
def fitted(monkeypatch, tmp_path):
    return run_fit(monkeypatch, tmp_path, [c[0] for c in CANDIDATES])


def test_get_param_names():
    assert get_param_names("a10*x0 + a2 + tanh(a1*x0)") == ["a1", "a2", "a10"]
    assert get_param_names("exp(-x0)") == []


def test_rof_status_and_parameter_counts(fitted):
    fc = fitted.func_candidates

    assert list(fc["ROF status"]) == [c[1] for c in CANDIDATES]
    assert list(fc["Num params"]) == [c[2] for c in CANDIDATES]
    assert list(fc["Num params floating"]) == [c[3] for c in CANDIDATES]
    assert list(fc["Num params fixed"]) == [c[2] - c[3] for c in CANDIDATES]

    for _, row in fc.iterrows():
        params = row["Parameters: (best-fit, +1, -1)"]
        assert len(row["Fixed params"]) == row["Num params fixed"]

        # Parameters held fixed are the only ones without uncertainty,
        # and they keep their PySR values.
        for name, (value, up, down) in params.items():
            if name in row["Fixed params"]:
                assert up == 0 and down == 0
                assert value == pytest.approx(row["Parameterization"][name], rel=1e-5)
            else:
                assert up > 0 and down < 0


def test_ndf_counts_fixed_parameters(fitted):
    fc = fitted.func_candidates

    # NDF counts every parameter in the function, floating or held fixed.
    assert list(fc["NDF"]) == [N - c[2] for c in CANDIDATES]

    for _, row in fc.iterrows():
        ndf = row["NDF"]
        assert row["Chi2/NDF"] == pytest.approx(row["Chi2"] / ndf, rel=1e-3)
        assert row["p-value"] == pytest.approx(scipy.stats.chi2.sf(row["Chi2"], ndf), rel=1e-3, abs=1e-12)

        # PySR fitted all the constants of the function before ROF, so the same NDF applies.
        assert row["p-value (before ROF)"] == pytest.approx(
            scipy.stats.chi2.sf(row["Chi2 (before ROF)"], ndf), rel=1e-3, abs=1e-12
        )


def test_fallback_when_every_fit_raises(monkeypatch, tmp_path):
    # log of a negative number gives NaN for most x, so LMFIT raises for every
    # combination of varying/fixed parameters (https://github.com/hftsoi/symbolfit/issues/40).
    fc = run_fit(monkeypatch, tmp_path, ["log(0.5 - 2.5*x0)"]).func_candidates

    assert fc["ROF status"][0] == "fallback_pysr"
    assert fc["Num params"][0] == 2
    assert fc["Num params floating"][0] == 0
    assert fc["NDF"][0] == N - 2


@pytest.mark.parametrize("num_fixed", [0, 2, 6])
def test_add_gof_ndf(num_fixed):
    """
    60 points, 6 fitted constants and Chi2 = 65 give NDF = 54 and p = 0.145,
    whether 0, 2 or all 6 constants were held fixed in the re-optimization
    (symbolfit <= 0.2.7 gave NDF = 54, 56 and 60 and p = 0.145, 0.192 and 0.307).
    """

    x = np.linspace(0.0, 1.0, N).reshape(-1, 1)
    sigma = np.full((N, 1), 0.1)
    values = {f"a{i + 1}": 0.5 * (i + 1) for i in range(6)}

    func = "a1 + a2*x0 + a3*x0**2 + a4*x0**3 + a5*x0**4 + a6*x0**5"
    y_pred = sum(values[f"a{i + 1}"] * x**i for i in range(6))

    # Residuals with Chi2 = 65 exactly.
    residual = np.where(np.arange(N) % 2 == 0, 1.0, -1.0).reshape(-1, 1) * sigma
    residual *= np.sqrt(65 / np.sum((residual / sigma) ** 2))
    y = y_pred - residual

    fixed = [f"a{i + 1}" for i in range(num_fixed)]
    params = {name: (value, 0, 0) if name in fixed else (value, 0.01, -0.01) for name, value in values.items()}

    # An unused entry in the parameterization (https://github.com/hftsoi/symbolfit/issues/18) is not counted.
    params["a7"] = (0.0, 0, 0)
    parameterization = {name: value for name, (value, _, _) in params.items()}

    fc = pd.DataFrame(
        {
            "Parameterized equation, unscaled": [func],
            "Parameterization": [parameterization],
            "Parameters: (best-fit, +1, -1)": [params],
        }
    )

    fc = add_gof(func_candidates=fc, x=x, y=y, y_up=sigma, y_down=sigma, dim=1)

    assert fc["NDF"][0] == 54
    assert fc["Chi2"][0] == pytest.approx(65)
    assert fc["p-value"][0] == pytest.approx(0.1450, abs=5e-4)
    assert fc["p-value (before ROF)"][0] == pytest.approx(0.1450, abs=5e-4)


def test_outputs(fitted, tmp_path):
    output_dir = str(tmp_path / "output")

    fitted.save_to_csv(output_dir=output_dir)
    compact = pd.read_csv(os.path.join(output_dir, "candidates_compact.csv"), index_col=0)
    assert {"ROF status", "Num params", "Num params floating", "NDF", "p-value"} <= set(compact.columns)
    assert list(compact.index) == [0, 1, 2, 3]

    full = pd.read_csv(os.path.join(output_dir, "candidates.csv"), index_col=0)
    assert {"ROF status", "Num params", "Num params floating", "Num params fixed", "Fixed params"} <= set(full.columns)

    # The fallback candidate is left out of the compact results only when asked,
    # and the other candidates keep their numbers.
    fitted.save_to_csv(output_dir=output_dir, exclude_fallback=True)
    compact = pd.read_csv(os.path.join(output_dir, "candidates_compact.csv"), index_col=0)
    assert list(compact.index) == [0, 1, 3]
    assert len(pd.read_csv(os.path.join(output_dir, "candidates.csv"), index_col=0)) == 4

    fitted.plot_to_pdf(output_dir=output_dir, exclude_fallback=True)
    for name in ["candidates", "candidates_sampling", "candidates_gof", "candidates_correlation"]:
        assert os.path.getsize(os.path.join(output_dir, f"{name}.pdf")) > 0

    fitted.print_candidate(candidate_number=1)
