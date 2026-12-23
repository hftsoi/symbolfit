"""
Tests of the goodness-of-fit tools for model selection: information criteria, ranking,
validation data, held-out points and toys.

PySR is not run: the candidate functions it would return are given directly (see mock_pysr.py).
test_selection_bias shows why these tools exist: choosing the candidate with the lowest
Chi2/NDF makes its in-sample p-value optimistic, while its p-value on independent
validation data is not.
"""

import contextlib
import io
import os

import numpy as np
import pandas as pd
import pytest
import scipy.stats

import symbolfit.symbolfit as sf
from symbolfit.gof import select_candidate, select_holdout

from .mock_pysr import FakePySR, mock_pysr_output
from .test_gof import CANDIDATES, N, SIGMA, X, Y, run_fit


def polynomial(degree):
    """A polynomial "found by PySR", with distinct constants so that each becomes a parameter."""
    return " + ".join(["1.01"] + [f"{1.01 + 0.01 * j:.2f}*x0**{j}" for j in range(1, degree + 1)])


# Candidate functions of increasing complexity, the true form (a quadratic) among them.
POLYNOMIALS = [polynomial(degree) for degree in range(7)]

# Quadratic toy dataset on [-1, 1].
N_POLY = 30
X_POLY = np.linspace(-1.0, 1.0, N_POLY)
MU_POLY = 1.0 + 0.5 * X_POLY - 0.8 * X_POLY**2
SIGMA_POLY = np.full(N_POLY, 0.2)


def fit_quiet(**kwargs):
    """SymbolFit.fit() on the given data with the mocked PySR search, without printing."""
    model = sf.SymbolFit(
        pysr_config=FakePySR(),
        max_complexity=None,
        input_rescale=False,
        scale_y_by=None,
        **kwargs,
    )
    with contextlib.redirect_stdout(io.StringIO()):
        model.fit()

    return model


def poly_data(rng):
    return list(MU_POLY + rng.normal(0.0, SIGMA_POLY))


@pytest.fixture
def fitted(monkeypatch, tmp_path):
    return run_fit(monkeypatch, tmp_path, [c[0] for c in CANDIDATES])


def test_information_criteria(fitted):
    for _, row in fitted.func_candidates.iterrows():
        k, n, chi2 = row["Num params"], N, row["Chi2"]
        assert row["AIC"] == pytest.approx(chi2 + 2 * k, rel=1e-3)
        assert row["AICc"] == pytest.approx(chi2 + 2 * k + 2 * k * (k + 1) / (n - k - 1), rel=1e-3)
        assert row["BIC"] == pytest.approx(chi2 + k * np.log(n), rel=1e-3)


def test_rank_candidates(fitted):
    ranked = fitted.rank_candidates(by="AICc")

    # Best first, fallback_pysr candidate (#2) left out, candidate numbers kept.
    assert list(ranked["AICc"]) == sorted(ranked["AICc"])
    assert 2 not in ranked.index
    assert set(fitted.rank_candidates(by="AICc", exclude_fallback=False).index) == {0, 1, 2, 3}
    assert select_candidate(fitted.func_candidates, "AICc") == ranked.index[0]

    # func_candidates itself is not reordered.
    assert list(fitted.func_candidates.index) == [0, 1, 2, 3]

    # p-values rank from high to low.
    by_p = fitted.rank_candidates(by="p-value")
    assert list(by_p["p-value"]) == sorted(by_p["p-value"], reverse=True)

    with pytest.raises(ValueError):
        fitted.rank_candidates(by="p-value (validation)")


def test_select_holdout():
    x = np.random.default_rng(0).permutation(np.arange(21.0)).reshape(-1, 1)

    # Every 3rd inner point in order of x; the edges (0 and 20) are never held out.
    mask = select_holdout(x, holdout_every_k=3)
    assert sorted(x[mask, 0]) == [3, 6, 9, 12, 15, 18]

    mask = select_holdout(x, holdout_fraction=0.25, holdout_seed=1)
    assert mask.sum() == 5
    assert not mask[(x[:, 0] == 0) | (x[:, 0] == 20)].any()
    assert (mask == select_holdout(x, holdout_fraction=0.25, holdout_seed=1)).all()

    for kwargs in [{"holdout_every_k": 1}, {"holdout_fraction": 0.0}, {"holdout_fraction": 0.99}]:
        with pytest.raises(ValueError):
            select_holdout(x, **kwargs)

    # 2D: points at the edge of either coordinate are never held out.
    grid = np.array([[i, j] for i in range(5) for j in range(5)], dtype=float)
    mask = select_holdout(grid, holdout_every_k=2)
    assert mask.any()
    assert not mask[(grid == 0).any(axis=1) | (grid == 4).any(axis=1)].any()


def test_holdout_in_fit(monkeypatch, tmp_path):
    model = run_fit(monkeypatch, tmp_path, [CANDIDATES[0][0]], holdout_every_k=4)
    fc = model.func_candidates

    # 58 inner points, every 4th held out.
    n_held = int(model.holdout_mask.sum())
    assert n_held == 14

    assert fc["NDF"][0] == N - n_held - fc["Num params"][0]
    assert fc["NDF (validation)"][0] == n_held
    assert fc["RMSE (validation)"][0] == pytest.approx(0.01, rel=0.5)
    assert 0 <= fc["p-value (validation)"][0] <= 1

    with pytest.raises(ValueError):
        run_fit(monkeypatch, tmp_path, [CANDIDATES[0][0]], holdout_every_k=4, holdout_fraction=0.2)

    with pytest.raises(ValueError):
        run_fit(
            monkeypatch,
            tmp_path,
            [CANDIDATES[0][0]],
            holdout_every_k=4,
            y_val=list(Y),
            y_up_val=list(SIGMA),
            y_down_val=list(SIGMA),
        )


def test_validation_data_and_outputs(monkeypatch, tmp_path):
    # Validation points between the training points.
    x_val = (X[:-1] + X[1:]) / 2
    y_val = np.exp(-2.0 * x_val) + x_val**2 + np.random.default_rng(2).normal(0.0, 0.01, x_val.size)
    sigma_val = list(np.full(x_val.size, 0.01))

    model = run_fit(
        monkeypatch,
        tmp_path,
        [c[0] for c in CANDIDATES],
        x_val=list(x_val),
        y_val=list(y_val),
        y_up_val=sigma_val,
        y_down_val=sigma_val,
    )
    fc = model.func_candidates
    assert (fc["NDF (validation)"] == N - 1).all()
    assert (fc["Chi2 (validation, data unc. only)"] >= fc["Chi2 (validation)"] * (1 - 1e-6)).all()

    output_dir = str(tmp_path / "output")
    model.save_to_csv(output_dir=output_dir)
    compact = pd.read_csv(os.path.join(output_dir, "candidates_compact.csv"), index_col=0)
    assert {"NDF (validation)", "Chi2 (validation)", "p-value (validation)", "RMSE (validation)"} <= set(compact.columns)

    model.plot_to_pdf(output_dir=output_dir)
    assert os.path.getsize(os.path.join(output_dir, "candidates_gof.pdf")) > 0

    # y_up_val and y_down_val are required when the fits use uncertainties.
    with pytest.raises(ValueError):
        run_fit(monkeypatch, tmp_path, [CANDIDATES[0][0]], y_val=list(Y))

    # Without uncertainties, only the RMSE on the validation data.
    model = run_fit(monkeypatch, tmp_path, [CANDIDATES[0][0]], y_val=list(Y), fit_y_unc=False)
    assert "RMSE (validation)" in model.func_candidates
    assert "p-value (validation)" not in model.func_candidates


def test_selection_bias(monkeypatch, tmp_path):
    """
    With the true functional form among the candidates and chosen in advance, both its
    in-sample p-value and its p-value on independent validation data are uniform.
    Choosing the candidate with the lowest Chi2/NDF on the training data makes its in-sample
    p-value optimistic (too often close to 1); its p-value on the validation data is not.
    """

    mock_pysr_output(monkeypatch, POLYNOMIALS)
    monkeypatch.chdir(tmp_path)
    rng = np.random.default_rng(0)
    sigma = list(SIGMA_POLY)

    p = {"true form": [], "true form (validation)": [], "selected": [], "selected (validation)": []}
    chi2_difference = []

    for _ in range(500):
        model = fit_quiet(
            x=list(X_POLY),
            y=poly_data(rng),
            y_up=sigma,
            y_down=sigma,
            max_stderr=1e12,  # keep all parameters floating
            y_val=poly_data(rng),
            y_up_val=sigma,
            y_down_val=sigma,
        )
        fc = model.func_candidates
        selected = select_candidate(fc, "Chi2/NDF")

        p["true form"].append(fc.loc[2, "p-value"])
        p["true form (validation)"].append(fc.loc[2, "p-value (validation)"])
        p["selected"].append(fc.loc[selected, "p-value"])
        p["selected (validation)"].append(fc.loc[selected, "p-value (validation)"])
        chi2_difference.append(fc.loc[2, "Chi2 (validation, data unc. only)"] - fc.loc[2, "Chi2 (validation)"])

    p = {name: np.array(values) for name, values in p.items()}

    def ks_uniform(values):
        return scipy.stats.kstest(values, "uniform").pvalue

    # Form fixed in advance: uniform in-sample and validation p-values.
    assert ks_uniform(p["true form"]) > 0.01
    assert ks_uniform(p["true form (validation)"]) > 0.01

    # Without the uncertainty of the fitted function, the validation Chi2 would be larger by
    # about the number of parameters (3) on average.
    assert 2 < np.mean(chi2_difference) < 4

    # Chosen by the lowest Chi2/NDF: the in-sample p-value is optimistic...
    assert ks_uniform(p["selected"]) < 1e-3
    assert np.mean(p["selected"]) > 0.53

    # ...but the validation p-value is not.
    assert np.mean(p["selected (validation)"]) < 0.52
    assert np.mean(p["selected (validation)"] > 0.9) < 0.12


def test_fixed_structure_toys(monkeypatch, tmp_path):
    mock_pysr_output(monkeypatch, [polynomial(2)])
    monkeypatch.chdir(tmp_path)
    sigma = list(SIGMA_POLY)
    model = fit_quiet(x=list(X_POLY), y=poly_data(np.random.default_rng(5)), y_up=sigma, y_down=sigma)

    summary = model.toys_fixed_structure(candidates=0, n_toys=400, seed=1)
    row = summary.loc[0]
    ndf = model.func_candidates.loc[0, "NDF"]

    # For a model linear in its parameters, the toy Chi2 follows chi2(NDF), so the toy
    # p-value agrees with the asymptotic one.
    assert row["Num toys failed"] == 0
    assert abs(np.mean(row["Chi2 toys"]) - ndf) < 4 * np.sqrt(2 * ndf / 400)
    assert row["p-value (fixed-structure toys)"] == pytest.approx(scipy.stats.chi2.sf(row["Chi2"], ndf), abs=0.08)
    assert model.func_candidates.loc[0, "p-value (fixed-structure toys)"] == row["p-value (fixed-structure toys)"]

    again = model.toys_fixed_structure(candidates=[0], n_toys=400, seed=1)
    assert again.loc[0, "p-value (fixed-structure toys)"] == row["p-value (fixed-structure toys)"]


def test_fixed_structure_toys_all_statuses(fitted):
    summary = fitted.toys_fixed_structure(n_toys=20, seed=0)

    assert list(summary.index) == [0, 1, 2, 3]
    assert (summary["Num toys"] > 0).all()
    assert summary["p-value (fixed-structure toys)"].between(0, 1).all()


def test_full_pipeline_toys(monkeypatch, tmp_path):
    mock_pysr_output(monkeypatch, POLYNOMIALS)
    monkeypatch.chdir(tmp_path)
    sigma = list(SIGMA_POLY)
    model = fit_quiet(
        x=list(X_POLY), y=poly_data(np.random.default_rng(7)), y_up=sigma, y_down=sigma, max_stderr=1e12
    )

    result = model.toys_full_pipeline(selection="Chi2/NDF", n_toys=40, seed=2)

    assert result["Selected candidate"] == select_candidate(model.func_candidates, "Chi2/NDF")
    assert result["Num toys"] == 40 and result["Num toys failed"] == 0
    assert len(result["Toys"]) == 40
    assert 0 <= result["p-value (full-pipeline toys)"] <= 1
    assert result["p-value (full-pipeline toys)"] == pytest.approx(
        np.mean(result["Toys"]["p-value"] <= result["p-value (data)"])
    )

    # Reproducible from the seed and the toy number, so batches can be combined.
    again = model.toys_full_pipeline(selection="Chi2/NDF", n_toys=40, seed=2)
    pd.testing.assert_frame_equal(again["Toys"], result["Toys"])
    batch = model.toys_full_pipeline(selection="Chi2/NDF", n_toys=10, seed=2, first_toy=40)
    assert list(batch["Toys"].index) == list(range(40, 50))

    # A selection rule given as a function.
    result = model.toys_full_pipeline(selection=lambda fc: 2, n_toys=5, seed=2)
    assert (result["Toys"]["Candidate"] == 2).all()
    assert (result["Toys"]["Num params"] == 3).all()
