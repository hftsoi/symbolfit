"""
Goodness of fit after model selection: validation data, held-out points,
toy-based calibration and ranking of candidates.

The in-sample p-value assumes the functional form was fixed in advance. Since PySR
chooses the form on the same data, and users then choose among the candidates, it is
optimistic for the chosen candidate. See docs/gof.md for what each tool here captures.
"""

import numpy as np
import scipy
from lmfit import Minimizer, Parameters

from .evaluate import *
from .utils import *


def make_function(func_str, dim):
    """
    Compile a parameterized function into a python function of the parameter values and x.

    Arguments
    ---------
    func_str (str):
        Parameterized function, e.g. the 'Parameterized equation, unscaled' column.

    dim (int):
        Dimension of x.


    Returns
    -------
    f (function):
        f(param_values, x) with param_values a dict {'a1': 1.2, ...} and x of shape (n, dim),
        returning the function values with shape (n, 1).
    """

    code = compile(re.sub(r"\b(a\d+)\b", r"_params['\1']", func_str), "<symbolfit function>", "eval")

    def f(param_values, x):
        namespace = {"_params": param_values}
        for i in range(dim):
            # In double precision: with float32 x, the derivatives in function_jacobian are mostly rounding noise.
            namespace[f"x{i}"] = np.reshape(x[:, i], (-1, 1)).astype(float)

        # Constant functions return a number: broadcast to one value per point.
        return np.broadcast_to(eval(code, globals(), namespace), (x.shape[0], 1)).astype(float)

    return f


def residual_sigma(residual, y_up, y_down):
    """
    Uncertainty of each data point for a residual (prediction - data), using the same
    convention as the fits: +1 sigma where the residual is positive, -1 sigma otherwise,
    and either one where the other is zero.
    """

    return np.where(residual > 0, np.where(y_up != 0, y_up, y_down), np.where(y_down != 0, y_down, y_up))


def param_covariance(func_candidate, names):
    """
    Covariance matrix of the parameters `names` of a candidate, from its 'Covariance' column
    (or from the parameter errors if there is no covariance matrix, e.g. a single floating
    parameter). Parameters held fixed have no uncertainty, so their rows and columns are zero.
    """

    params = func_candidate["Parameters: (best-fit, +1, -1)"]
    covariance = func_candidate["Covariance"] or {}

    cov = np.zeros((len(names), len(names)))
    for i, p in enumerate(names):
        for j, q in enumerate(names):
            if i == j:
                cov[i, i] = covariance.get(f"{p}, {p}", params[p][1] ** 2)
            else:
                cov[i, j] = covariance.get(f"{p}, {q}", covariance.get(f"{q}, {p}", 0.0))

    return cov


def function_jacobian(f, param_values, names, x):
    """
    Derivatives of a function with respect to the parameters `names`, by central finite
    differences, with shape (n, len(names)).
    """

    jacobian = np.zeros((x.shape[0], len(names)))
    for j, name in enumerate(names):
        step = 1e-6 * abs(param_values[name]) if param_values[name] != 0 else 1e-6
        up = dict(param_values, **{name: param_values[name] + step})
        down = dict(param_values, **{name: param_values[name] - step})
        jacobian[:, j] = ((f(up, x) - f(down, x)) / (2 * step)).flatten()

    return jacobian


def chi2_with_prediction_unc(residual, sigma, jacobian, cov):
    """
    Chi2 of residuals on data not used in the fit, including the uncertainty of the fitted
    function itself: chi2 = r^T (D + J C J^T)^-1 r, with D = diag(sigma^2), J the jacobian
    of the function and C the covariance of its parameters. Without the J C J^T term,
    chi2 is on average N + (number of floating parameters) rather than N.
    Computed from a singular value decomposition of J C J^T, so no N x N matrix is inverted.

    Returns
    -------
    chi2 (float):
        Chi2 including the uncertainty of the fitted function. NaN if that uncertainty is more
        than 1e10 sigma at some point: the function is useless there, and rounding would dominate.

    chi2_data (float):
        Chi2 with the data uncertainties only, r^T D^-1 r.
    """

    r = residual.flatten() / sigma.flatten()
    chi2_data = r @ r

    if len(cov) == 0:
        return chi2_data, chi2_data

    # J C J^T = B B^T, in units of sigma. The parameters are in units of their errors, because these can differ
    # by many orders of magnitude (e.g. for x in GeV). Negative eigenvalues from rounding are set to zero.
    errors = np.sqrt(np.diag(cov))
    eigenvalues, eigenvectors = np.linalg.eigh(cov / np.outer(errors, errors))
    b = (jacobian * errors / sigma.reshape(-1, 1)) @ (eigenvectors * np.sqrt(np.clip(eigenvalues, 0, None)))

    if not np.abs(b).max() < 1e10:  # also true for NaN
        return np.nan, chi2_data

    # With B = U S V^T, chi2 = r^T (1 + B B^T)^-1 r is this sum of squares, which cannot become negative.
    u, s, _ = np.linalg.svd(b, full_matrices=False)
    projection = u.T @ r
    chi2 = np.sum((r - u @ projection) ** 2) + np.sum(projection**2 / (1 + s**2))

    return chi2, chi2_data


def check_validation_data(x_val, y_val, y_up_val, y_down_val):
    """
    Validation data (an independent dataset or held-out points) as arrays of floats. Called before
    the search, which can take hours: raises ValueError if a value is missing, NaN or infinite.
    """

    checked = []
    for name, values in [("x", x_val), ("y", y_val), ("y_up", y_up_val), ("y_down", y_down_val)]:
        values = None if values is None else np.asarray(values, dtype=float)
        if values is not None and not np.isfinite(values).all():
            raise ValueError(f"The validation data (or held-out points) have missing or infinite values in {name}.")

        checked.append(values)

    return tuple(checked)


def add_validation_gof(func_candidates, x_val, y_val, y_up_val, y_down_val, dim):
    """
    Compute goodness-of-fit metrics on validation data, i.e. data not used in the fit:
    an independent dataset or held-out points.

    Arguments
    ---------
    func_candidates (pd.dataframe):
        The full dataframe containing all function candidates.

    x_val, y_val (np.ndarray):
        Validation data, shapes (n_val, dim) and (n_val, 1).

    y_up_val, y_down_val (np.ndarray | None):
        +/-1 sigma of y_val, or None if the fits do not use uncertainties.

    dim (int):
        Dimension of x.


    Returns
    -------
    func_candidates (pd.dataframe):
        Add new columns:
            RMSE (validation),
            NDF (validation): number of validation points, since nothing was fitted to them,
            Chi2 (validation): including the uncertainty of the fitted function (J C J^T),
            Chi2/NDF (validation),
            p-value (validation),
            Chi2 (validation, data unc. only): without the uncertainty of the fitted function,
                which makes it on average N_val + (number of floating parameters).
        They are NaN for a candidate that cannot be evaluated at some validation points.
    """

    columns = {
        "RMSE (validation)": [],
        "NDF (validation)": [],
        "Chi2 (validation)": [],
        "Chi2/NDF (validation)": [],
        "p-value (validation)": [],
        "Chi2 (validation, data unc. only)": [],
    }
    not_scored = []

    for i in range(len(func_candidates)):
        func_candidate = func_candidates.iloc[i]
        params = func_candidate["Parameters: (best-fit, +1, -1)"]

        f = make_function(func_candidate["Parameterized equation, unscaled"], dim)
        names = get_param_names(func_candidate["Parameterized equation, unscaled"])
        values = {name: float(params[name][0]) for name in names}

        rmse = chi2 = chi2_data = np.nan

        # The search is already done here, so a candidate that cannot be scored must not stop the fit.
        try:
            residual = f(values, x_val) - y_val
            rmse = np.sqrt(np.mean(residual**2))

            if y_up_val is not None and y_down_val is not None:
                # Only parameters with an uncertainty contribute to the uncertainty of the function.
                floating = [name for name in names if params[name][1] != 0]
                cov = param_covariance(func_candidate, floating)
                jacobian = function_jacobian(f, values, floating, x_val)

                chi2, chi2_data = chi2_with_prediction_unc(
                    residual, residual_sigma(residual, y_up_val, y_down_val), jacobian, cov
                )

        except Exception:
            pass

        if not np.isfinite(rmse):
            rmse = np.nan

        columns["RMSE (validation)"].append(round_a_number(rmse, 4))

        if y_up_val is None or y_down_val is None:
            continue

        if np.isnan(chi2):
            not_scored.append(f"#{func_candidates.index[i]}")

        ndf = y_val.size

        columns["NDF (validation)"].append(ndf)
        columns["Chi2 (validation)"].append(round_a_number(chi2, 4))
        columns["Chi2/NDF (validation)"].append(round_a_number(chi2 / ndf, 4))
        columns["p-value (validation)"].append(round_a_number(scipy.stats.chi2.sf(chi2, ndf), 4))
        columns["Chi2 (validation, data unc. only)"].append(round_a_number(chi2_data, 4))

    for name, values in columns.items():
        if len(values) == len(func_candidates):
            func_candidates[name] = values

    if len(not_scored) > 0:
        print(
            f"Note: no Chi2 (validation) for candidates {', '.join(not_scored)}: the function or its uncertainty "
            "blows up at some validation points."
        )

    return func_candidates


def select_holdout(x, holdout_fraction=None, holdout_every_k=None, holdout_seed=None):
    """
    Choose the data points to hold out of the fit.

    Points at the edge of the x range (the minimum or maximum of any coordinate) are never
    held out, so that held-out points are interpolated and the x rescaling is unchanged.

    Arguments
    ---------
    x (np.ndarray):
        Independent variable, shape (n, dim).

    holdout_fraction (float | None):
        Hold out this fraction of all points, chosen at random among the inner points.

    holdout_every_k (int | None):
        Hold out every k-th inner point, in order of x for 1D data, in the input order otherwise.

    holdout_seed (int | None):
        Random seed for holdout_fraction.


    Returns
    -------
    holdout (np.ndarray):
        Boolean mask of the held-out points, shape (n,).
    """

    n = x.shape[0]
    edge = np.any((x == x.min(axis=0)) | (x == x.max(axis=0)), axis=1)
    inner = np.flatnonzero(~edge)

    if x.shape[1] == 1:
        inner = inner[np.argsort(x[inner, 0], kind="stable")]

    holdout = np.zeros(n, dtype=bool)

    if holdout_every_k is not None:
        if int(holdout_every_k) != holdout_every_k or holdout_every_k < 2:
            raise ValueError(f"holdout_every_k must be an integer >= 2, got {holdout_every_k}.")

        holdout[inner[int(holdout_every_k) - 1 :: int(holdout_every_k)]] = True

    else:
        if not 0 < holdout_fraction < 1:
            raise ValueError(f"holdout_fraction must be between 0 and 1, got {holdout_fraction}.")

        n_holdout = int(round(holdout_fraction * n))
        if n_holdout > len(inner):
            raise ValueError(
                f"holdout_fraction = {holdout_fraction} asks for {n_holdout} held-out points, "
                f"but only {len(inner)} points are not at the edge of the x range."
            )

        holdout[np.random.default_rng(holdout_seed).choice(inner, size=n_holdout, replace=False)] = True

    if not holdout.any():
        raise ValueError("No data point is held out: increase holdout_fraction or decrease holdout_every_k.")

    return holdout


def metric_ascending(metric):
    """
    Whether smaller values of a metric are better: True for e.g. Chi2/NDF, AICc and RMSE,
    False for p-values and R2.
    """

    return not (metric.startswith("p-value") or metric.startswith("R2"))


def rank_func_candidates(func_candidates, by, ascending=None, exclude_fallback=True):
    """
    Sort the candidates by a metric, best first, keeping their numbers (dataframe index).

    Arguments
    ---------
    func_candidates (pd.dataframe):
        The full dataframe containing all function candidates.

    by (str):
        Column to sort by, e.g. 'AICc' or 'p-value (validation)'.

    ascending (bool | None):
        Sort order; None to use metric_ascending(by).

    exclude_fallback (bool):
        Leave out the candidates whose re-optimization failed ('fallback_pysr').


    Returns
    -------
    func_candidates (pd.dataframe):
        Sorted copy; candidates without a value of the metric come last.
    """

    if by not in func_candidates.columns:
        raise ValueError(
            f"No column '{by}' to rank the candidates by. "
            "Chi2-based metrics need y uncertainties, and validation metrics need validation data."
        )

    if ascending is None:
        ascending = metric_ascending(by)

    if exclude_fallback and "ROF status" in func_candidates.columns:
        func_candidates = func_candidates[func_candidates["ROF status"] != "fallback_pysr"]

    return func_candidates.sort_values(by, ascending=ascending, kind="stable", na_position="last")


def select_candidate(func_candidates, selection, exclude_fallback=True):
    """
    Number (dataframe index) of the candidate chosen by an automated selection rule.

    Arguments
    ---------
    func_candidates (pd.dataframe):
        The full dataframe containing all function candidates.

    selection (str | callable):
        A metric column, whose best value wins (see rank_func_candidates), or a function
        taking func_candidates and returning the number of the chosen candidate.

    exclude_fallback (bool):
        For a metric: leave out the candidates whose re-optimization failed.


    Returns
    -------
    candidate number, or None if no candidate has a value of the metric.
    """

    if callable(selection):
        return selection(func_candidates)

    ranked = rank_func_candidates(func_candidates, by=selection, exclude_fallback=exclude_fallback)
    ranked = ranked[ranked[selection].notna()]

    return ranked.index[0] if len(ranked) > 0 else None


def generate_toy(y_pred, y_up, y_down, rng):
    """
    Pseudo-data around a function: Gaussian fluctuations with the data uncertainties,
    using the same convention as the fits (data below the function fluctuate with +1 sigma,
    data above it with -1 sigma), so asymmetric uncertainties are only approximated.
    """

    z = rng.standard_normal(y_pred.shape)
    sigma_down = np.where(y_up != 0, y_up, y_down)
    sigma_up = np.where(y_down != 0, y_down, y_up)

    return y_pred + np.where(z > 0, z * sigma_up, z * sigma_down)


def refit_chi2(f, names, start, x, y, y_up, y_down, loss_weights=None):
    """
    Chi2 of a fixed functional form after fitting all its parameters to (x, y) with LMFIT, starting
    from `start`. As in SymbolFit.fit(), the fit minimizes the weighted loss if there are loss_weights,
    and Chi2 otherwise. Returns NaN if the function cannot be evaluated at `start`.
    """

    # Fit the ratios to the starting values, because the parameters can differ by many orders of magnitude.
    scale = {name: start[name] if start[name] != 0 else 1.0 for name in names}
    best = {"loss": np.inf, "chi2": np.nan}

    def residual(params):
        res = f({name: params[name].value * scale[name] for name in names}, x) - y
        pull = (res / residual_sigma(res, y_up, y_down)).flatten()
        weighted = pull if loss_weights is None else (res * np.sqrt(loss_weights)).flatten()

        # Keep the best point met, since LMFIT returns the last one if it reaches its evaluation limit.
        loss = np.sum(weighted**2)
        if loss < best["loss"]:
            best.update(loss=loss, chi2=float(np.sum(pull**2)))

        return weighted

    params = Parameters()
    for name in names:
        params.add(name, value=start[name] / scale[name])

    try:
        if len(names) == 0:
            residual(params)

        else:
            # 'propagate': a step to a point where the function is undefined is rejected, and the fit goes on.
            Minimizer(residual, params, nan_policy="propagate").minimize()

    except Exception:
        pass

    return best["chi2"]


def fixed_structure_toys(func_candidate, x, y, y_up, y_down, dim, n_toys, rng, loss_weights=None):
    """
    Toy-based p-value of a candidate with its functional form held fixed: generate pseudo-data
    from the best-fit function with the data uncertainties, refit all its parameters on the data
    and on the pseudo-data in the same way, and count how often the toy Chi2 is at least the one
    on the data. This captures non-asymptotic and non-linear effects, but not the effect of having
    chosen the functional form on these data.

    Returns
    -------
    result (dict):
        'Chi2' (of the candidate), 'Chi2 (refitted)' (on the data with all parameters refitted, compared
        with the toys), 'p-value (fixed-structure toys)', 'p-value error (fixed-structure toys)',
        'Num toys', 'Num toys failed', and 'Chi2 toys' (array). The p-value is NaN if the function has
        at least as many parameters as there are data points, like the in-sample one.
    """

    eq = func_candidate["Parameterized equation, unscaled"]
    names = get_param_names(eq)
    params = func_candidate["Parameters: (best-fit, +1, -1)"]
    best = {name: float(params[name][0]) for name in names}

    f = make_function(eq, dim)
    y_pred = f(best, x)
    res = y_pred - y
    chi2 = float(np.sum((res / residual_sigma(res, y_up, y_down)) ** 2))

    # With parameters held fixed in the re-optimization, the candidate is not at the minimum of its form.
    chi2_refitted = refit_chi2(f, names, best, x, y, y_up, y_down, loss_weights)

    chi2_toys = np.array(
        [
            refit_chi2(f, names, best, x, generate_toy(y_pred, y_up, y_down, rng), y_up, y_down, loss_weights)
            for _ in range(n_toys)
        ]
    )

    ok = np.isfinite(chi2_toys)
    n_ok = int(ok.sum())
    p = float(np.mean(chi2_toys[ok] >= chi2_refitted)) if n_ok > 0 and y.size > len(names) else np.nan

    return {
        "Chi2": chi2,
        "Chi2 (refitted)": chi2_refitted,
        "p-value (fixed-structure toys)": p,
        "p-value error (fixed-structure toys)": np.sqrt(p * (1 - p) / n_ok) if n_ok > 0 else np.nan,
        "Num toys": n_ok,
        "Num toys failed": n_toys - n_ok,
        "Chi2 toys": chi2_toys[ok],
    }
