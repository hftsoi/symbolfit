"""
Tests of the goodness-of-fit tools on data and candidates that are easy to get wrong: badly
scaled functions, functions that blow up, other number types, missing values, parameters held
fixed, loss_weights, selection rules that cannot work on toys, models saved by older versions.

PySR is not run: the candidate functions it would return are given directly (see mock_pysr.py).
"""

import contextlib
import io
import pickle

import numpy as np
import pytest

import symbolfit.gof as gof
import symbolfit.symbolfit as sf

from .mock_pysr import FakePySR, mock_pysr_output
from .test_model_selection import N_POLY, POLYNOMIALS, SIGMA_POLY, X_POLY, poly_data

SIGMA = list(SIGMA_POLY)


@pytest.fixture
def fit(monkeypatch, tmp_path):
    """fit(equations, **kwargs): SymbolFit.fit() of a quadratic toy dataset, with PySR returning `equations`."""
    monkeypatch.chdir(tmp_path)

    def run(equations, **kwargs):
        mock_pysr_output(monkeypatch, equations)
        data = dict(x=list(X_POLY), y=poly_data(np.random.default_rng(7)), y_up=SIGMA, y_down=SIGMA)
        settings = dict(max_complexity=None, input_rescale=False, scale_y_by=None, max_stderr=1e12)
        model = sf.SymbolFit(**{"pysr_config": FakePySR(), **data, **settings, **kwargs})
        quiet(model.fit)
        return model

    return run


def quiet(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


def validation_data(**kwargs):
    data = dict(x_val=list(X_POLY), y_val=poly_data(np.random.default_rng(8)), y_up_val=SIGMA, y_down_val=SIGMA)
    return {**data, **kwargs}


def test_star_import_does_not_replace_user_names():
    names = {}
    exec("from symbolfit.symbolfit import *", names)
    assert not {"io", "contextlib"} & set(names)


def test_model_saved_by_an_older_version(fit):
    model = fit(POLYNOMIALS[:3])
    for name in ["y_val", "x_val", "y_up_val", "y_down_val", "holdout_fraction", "holdout_every_k", "holdout_seed"]:
        del model.__dict__[name]
    del model.__dict__["holdout_mask"]

    model = pickle.loads(pickle.dumps(model))
    quiet(model.toys_fixed_structure, n_toys=2)
    quiet(model.fit)


def test_chi2_with_prediction_unc():
    rng = np.random.default_rng(0)
    r, sigma, jacobian = rng.normal(size=20), rng.uniform(0.3, 0.7, size=20), rng.normal(size=(20, 3))
    a = rng.normal(size=(5, 3))
    cov = a.T @ a / 5
    expected = r @ np.linalg.solve(np.diag(sigma**2) + jacobian @ cov @ jacobian.T, r)
    assert gof.chi2_with_prediction_unc(r, sigma, jacobian, cov)[0] == pytest.approx(expected)

    # The same function with its parameters in other units.
    units = np.array([1e-15, 1.0, 1e12])
    chi2, chi2_data = gof.chi2_with_prediction_unc(r, sigma, jacobian / units, cov * np.outer(units, units))
    assert chi2 == pytest.approx(expected)
    assert chi2_data == pytest.approx(np.sum((r / sigma) ** 2))

    # A function that blows up at one point has no meaningful Chi2.
    for size in [1e20, np.inf, np.nan]:
        jacobian[4, 0] = size
        assert np.isnan(gof.chi2_with_prediction_unc(r, sigma, jacobian, cov)[0])


def test_candidate_that_blows_up_does_not_stop_the_fit(fit):
    # The second function has a pole at a validation point, the third one overflows there.
    equations = ["1.01 + 0.52*x0", "1.01 + 0.52*x0 + 1.03e-9/(x0 - 3)", "1.01 + 0.52*x0 + 1.03e-9*exp(400*x0)"]
    data = validation_data(x_val=[*X_POLY[1:], 3.0])
    model = fit(equations, **data)
    for name in ["RMSE (validation)", "Chi2 (validation)", "p-value (validation)"]:
        assert list(np.isfinite(model.func_candidates[name])) == [True, False, False]

    assert model.rank_candidates(by="p-value (validation)").index[0] == 0

    # The outputs are also written if there is no candidate with a score.
    for m in [model, fit(equations[1:], **data)]:
        quiet(m.save_to_csv, output_dir="output")
        quiet(m.plot_to_pdf, output_dir="output")


def test_validation_data_types(fit):
    x = np.arange(1, N_POLY + 1)
    y = 1.0 + 3.0 / x**2 + np.random.default_rng(3).normal(0.0, 0.2, N_POLY)

    def p_value(x_val, y_val):
        kwargs = validation_data(x=list(x.astype(float)), y=list(y), x_val=x_val, y_val=y_val)
        return fit(["1.01 + 3.02*x0**(-2)"], **kwargs).func_candidates["p-value (validation)"][0]

    # Integers, single precision and columns of a mixed table are all used in double precision.
    expected = p_value(list(x.astype(float)), list(y))
    assert p_value([int(v) for v in x], list(y)) == expected
    assert p_value(x.astype(np.float32).reshape(-1, 1), y.astype(object)) == expected

    # Missing values are found before the search.
    config = FakePySR()
    for name in ["x_val", "y_val", "y_up_val", "y_down_val"]:
        for missing in [np.nan, None]:
            values = list(validation_data()[name])
            values[3] = missing
            with pytest.raises(ValueError, match="missing or infinite"):
                fit(POLYNOMIALS[:2], pysr_config=config, **validation_data(**{name: values}))

    assert config.params == {}


def test_fixed_structure_toys_refit_the_data_like_the_toys(fit):
    # The cubic term is not significant, so it is held fixed at the PySR value.
    model = fit(["1.01 + 0.52*x0 - 0.83*x0**2 + 0.31*x0**3"], max_stderr=20)
    assert list(model.func_candidates["ROF status"]) == ["partial_fixed"]
    row = quiet(model.toys_fixed_structure, n_toys=20, seed=1).loc[0]

    coefficients = np.polyfit(X_POLY, model.y, 3)
    minimum = np.sum(((np.polyval(coefficients, X_POLY) - model.y) / SIGMA_POLY) ** 2)
    assert row["Chi2 (refitted)"] == pytest.approx(minimum, rel=1e-6)
    assert row["Chi2"] == pytest.approx(model.func_candidates["Chi2"][0], rel=1e-3)
    assert row["Chi2"] > minimum + 0.1


def test_refit_chi2():
    x, sigma = np.linspace(0.0, 4.0, 40).reshape(-1, 1), np.full((40, 1), 0.3)
    y = 2.0 + 0.7 * x + np.random.default_rng(1).normal(0.0, sigma)
    weights = np.where(x > 2.0, 25.0, 1.0)

    # Same loss as in SymbolFit.fit(): with loss_weights, Chi2 is not minimized.
    root = np.sqrt(weights)
    design = np.hstack([np.ones_like(x), x])
    beta = np.linalg.lstsq(design * root, y * root, rcond=None)[0]
    expected = np.sum(((design @ beta - y) / sigma) ** 2)
    f = gof.make_function("a1 + a2*x0", 1)
    start = {"a1": 1.0, "a2": 1.0}
    assert gof.refit_chi2(f, ["a1", "a2"], start, x, y, sigma, sigma, weights) == pytest.approx(expected)

    # Trial steps where the function is undefined do not end the fit.
    f = gof.make_function("a1*(x0 + a2)**a3 + a4", 1)
    truth = {"a1": 3.0, "a2": 0.02, "a3": 0.45, "a4": 1.0}
    for seed in range(20):
        y = f(truth, x) + np.random.default_rng(seed).normal(0.0, sigma)
        at_truth = np.sum(((f(truth, x) - y) / sigma) ** 2)
        assert gof.refit_chi2(f, list(truth), truth, x, y, sigma, sigma) < at_truth


def test_no_p_value_without_degrees_of_freedom(fit):
    x, y = [0.0, 1.0, 2.0, 3.0, 4.0], [1.0, 1.9, 3.2, 3.8, 5.3]
    model = fit(POLYNOMIALS[:6], x=x, y=y, y_up=[0.1] * 5, y_down=[0.1] * 5)

    p_values = quiet(model.toys_fixed_structure, n_toys=5, seed=1)["p-value (fixed-structure toys)"]
    assert list(np.isfinite(p_values)) == [True, True, True, True, False, False]

    with pytest.raises(ValueError, match="no p-value"):
        model.toys_full_pipeline(selection=lambda fc: 4, n_toys=2)


def test_selection_rules(fit, monkeypatch):
    config = FakePySR()
    model = fit(POLYNOMIALS[:4], pysr_config=config, random_seed=10, **validation_data())
    before = dict(config.params)

    # A rule that the toys cannot follow is refused before any search.
    for rule in ["p-value (validation)", lambda fc: fc["p-value (validation)"].idxmax()]:
        with pytest.raises((ValueError, KeyError)):
            model.toys_full_pipeline(selection=rule, n_toys=2)

    assert config.params == before

    # A toy without the chosen candidate number is a failed toy, and the other toys are kept.
    outputs = iter([POLYNOMIALS[:4], POLYNOMIALS[:2], POLYNOMIALS[:4]])

    def search(pysr_dir, x):
        mock_pysr_output(monkeypatch, next(outputs))
        found = sf.parse_pysr_equ(pysr_dir, x)
        monkeypatch.setattr(sf, "parse_pysr_equ", search)
        return found

    monkeypatch.setattr(sf, "parse_pysr_equ", search)
    result = quiet(model.toys_full_pipeline, selection=lambda fc: 3, n_toys=3, seed=1)
    assert (result["Num toys"], result["Num toys failed"]) == (2, 1)
