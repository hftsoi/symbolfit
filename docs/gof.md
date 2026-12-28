# Goodness of fit and model selection

SymbolFit reports for every candidate function its Chi2, NDF, Chi2/NDF and p-value on the data it was fitted to (the *in-sample* goodness of fit). This page explains what these numbers mean, why the in-sample p-value is optimistic for a candidate you choose among many, and which tools give an honest goodness of fit.

## What the in-sample p-value means

For each candidate,

- `Chi2` is the sum over data points of `(f(x) - y)^2 / sigma^2`, with `sigma` taken from `y_up` where the function is above the data and from `y_down` otherwise;
- `NDF` is the number of data points minus `Num params`, the number of parameters in the function. This includes parameters held fixed at their PySR values in the re-optimization (`ROF status` = `partial_fixed` or `fallback_pysr`): PySR fitted them to the same data, so they used up degrees of freedom too;
- `p-value` is the probability that a chi2 distribution with `NDF` degrees of freedom exceeds `Chi2`.

This p-value is valid if the functional form was **fixed before looking at the data**, the uncertainties are Gaussian and correct, and the function is close to linear in its parameters around the best fit. Then, if the functional form is correct, the p-value is uniformly distributed between 0 and 1.

## Why it is optimistic for the candidate you choose

SymbolFit does not fix the functional form in advance: PySR searches over many expressions and keeps the best one of each complexity *on these data*, and you then choose among tens of candidates, often over several runs with different seeds. Choosing the form uses up degrees of freedom that NDF does not count. So the chosen candidate's Chi2 is biased low, and its p-value is too often close to 1, even when the true function is among the candidates.

The [calibration study](demo/gof_calibration.md) shows this with the full PySR search: on toys where the model is correct, the candidate with the lowest Chi2/NDF has an in-sample p-value above 0.9 in 19% of the toys instead of 10%, while its p-value on independent validation data is not optimistic (if anything, it is pessimistic, for reasons explained there).

In practice, the in-sample p-value of the chosen candidate is therefore **not evidence that it describes the data**. It says even less about how well the function interpolates or extrapolates, e.g. across a blinded signal window, where the goodness of fit in the sidebands does not test the function at all.

## Tools for an honest goodness of fit

| Tool | What it captures | Cost |
|------|------------------|------|
| [Independent validation data](#independent-validation-data) | Search, choice of candidate, overfitting | Needs a second, independent dataset |
| [Held-out points](#held-out-points) | Same, for interpolation between neighbouring points | Fewer points in the fit |
| [Toys with the form fixed](#toys-with-the-functional-form-fixed) | Non-linear parameters; **not** the choice of form | Seconds to minutes per candidate |
| [Toys of the full pipeline](#toys-of-the-full-pipeline) | Most of the effect of the search and choice of candidate, if the choice is an automated rule | One PySR search per toy |
| [Information criteria](#information-criteria) | Penalty for the number of parameters, for ranking | Free |

All of them are off by default, except the `AIC`, `AICc` and `BIC` columns, which are always added when the fits use y uncertainties.

### Independent validation data

Give a second dataset at the same x that is independent of the one used in the fit, for example from an odd/even split of the events:

``` python
model = SymbolFit(
    x = x,
    y = y_even, y_up = y_up_even, y_down = y_down_even,
    y_val = y_odd, y_up_val = y_up_odd, y_down_val = y_down_odd,
    ...
)
model.fit()
model.rank_candidates(by = 'p-value (validation)')
```

Every candidate is then also scored on the validation data, with columns `RMSE (validation)`, `Chi2 (validation)`, `NDF (validation)`, `Chi2/NDF (validation)` and `p-value (validation)`, which also appear in `candidates_compact.csv`, the plot titles and `candidates_gof.pdf`. Use `x_val` if the validation data are at different x.

The validation data need the same normalization as the training data. For an unequal split of the events, multiply `y_val`, `y_up_val` and `y_down_val` by (training events) / (validation events); otherwise even the true function fails the comparison.

`NDF (validation)` is the number of validation points, since nothing was fitted to them. But the fitted function has its own statistical uncertainty, and comparing it with new data adds that uncertainty to the data's: without it, Chi2 on the validation data would be on average NDF + (number of floating parameters), and its p-value too small. `Chi2 (validation)` therefore uses the data uncertainties plus the uncertainty of the function from the parameter covariance matrix (`J C J^T`, with `J` the derivatives of the function with respect to its parameters). The Chi2 with data uncertainties only is in the `Chi2 (validation, data unc. only)` column of `candidates.csv`.

Things to keep in mind:

- After the form was chosen on the training data, the validation p-value is not exactly uniform either: it is small more often when the chosen candidate is overfitted or has the wrong shape, which is what it should detect, and when the uncertainty of the function is underestimated, e.g. because parameters were held fixed in the re-optimization ([#77](https://github.com/hftsoi/symbolfit/issues/77)). In the [calibration study](demo/gof_calibration.md), both effects make it pessimistic.
- If you *choose* the candidate by its validation metrics, its validation p-value becomes optimistic in turn, for the same reason as the in-sample one. To quote a goodness of fit after choosing on validation data, use a third dataset, or report how the choice was made.
- Parameters held fixed in the re-optimization have no uncertainty, so they do not contribute to `J C J^T` ([#77](https://github.com/hftsoi/symbolfit/issues/77)).
- With an odd/even split, each half has half of the events. After choosing the form, you can refit it on all the data, but the honest goodness-of-fit statement is the one on the validation data.

### Held-out points

If no independent dataset exists, hold out some points from the search and the fits, and use them as validation data:

``` python
model = SymbolFit(x = x, y = y, y_up = y_up, y_down = y_down,
                  holdout_every_k = 4,   # or holdout_fraction = 0.25, holdout_seed = 1
                  ...)
```

Points at the edge of the x range are never held out, so the held-out points are interpolated and the x rescaling is unchanged. The fit uses the remaining points (`model.holdout_mask` marks the held-out ones), and the validation columns are computed on the held-out points as above.

Held-out points have limitations:

- they test interpolation between neighbouring points that follow the same smooth trend, so they can miss a wrong shape on scales larger than the spacing between points, or in a region without data;
- they reduce the data used in the search and the fits.

An independent dataset is better when one is available.

### Toys with the functional form fixed

``` python
model.toys_fixed_structure(candidates = [3, 7], n_toys = 1000, seed = 1)
```

For each candidate, pseudo-datasets are generated from its best-fit function with the data uncertainties, all its parameters are refitted, and the p-value is the fraction of toys with a Chi2 at least as large as on the data (`p-value (fixed-structure toys)`, also added to `func_candidates`). This replaces the asymptotic chi2 distribution, which can be inaccurate for parameters that enter the function non-linearly.

The data are refitted in the same way as the toys, with all parameters floating. So for a candidate with parameters held fixed in the re-optimization, this is the p-value of its functional form, not of the reported parameter values. If `Chi2 (refitted)` is much lower than `Chi2`, the reported values are not at the best fit.

It does **not** capture the effect of having chosen the form on the same data: like the in-sample p-value, it is optimistic for a chosen candidate.

### Toys of the full pipeline

``` python
result = model.toys_full_pipeline(selection = 'AICc', n_toys = 50, seed = 1)
result['p-value (full-pipeline toys)']
```

Pseudo-datasets are generated from the best-fit function of the candidate that `selection` chooses on the data. On each, the whole pipeline is rerun with the same settings (PySR search, re-optimization, goodness of fit), and `selection` chooses a candidate again. The p-value is the fraction of toys whose chosen candidate has an in-sample p-value at most the one on the data. This accounts for most of the effect of the search and the choice of candidate, **provided the choice is made by the rule alone**: a column whose best value wins (`'Chi2/NDF'`, `'p-value'`, `'AICc'`, `'BIC'`, ...), or a function of `func_candidates` that returns a candidate number. Choices made by looking at the plots, or by rerunning with new seeds until a fit looks good, cannot be replayed in toys. The rule cannot use validation columns, since toys have no validation data.

The result is less optimistic than the in-sample p-value, but still not fully honest: the pseudo-data come from the chosen function, which already follows some of the noise in the data. It works better for AICc or BIC than for the lowest Chi2/NDF, and helps little if the chosen function has more parameters than needed. Independent validation data are better.

Each toy is a full PySR search, so this takes about as long as `n_toys` fits. The statistical uncertainty of the p-value is `sqrt(p (1 - p) / n_toys)` (`p-value error (full-pipeline toys)`). With `n_toys` toys, a p-value of 0 only means that it is below about `3 / n_toys`.

Toys are reproducible from `seed` and the toy number, so they can be run in parallel batches with the same `seed` and `random_seed` and different `first_toy`. **Run every batch in its own folder**: `fit()` deletes and reuses `./outputs_tmp`, so jobs in one folder crash or mix up their searches. The p-value of all batches together is the fraction with `p-value` at most `result['p-value (data)']` among the rows of the combined `result['Toys']` tables that have a `p-value`.

### Information criteria

`candidates.csv` has `AIC = Chi2 + 2k`, `AICc = AIC + 2k(k + 1)/(N - k - 1)` and `BIC = Chi2 + k ln(N)`, with `k` = `Num params` and `N` the number of data points. Lower is better, and only differences between candidates matter. Note that PySR's `Complexity` counts the nodes of the expression tree, not the parameters.

Unlike an F-test, they can compare functions that are not nested, as long as all of them were fitted to the same data points with the same uncertainties, as in one `fit()`. They penalize the number of parameters, so choosing by AICc or BIC overfits less than choosing by the lowest Chi2/NDF. But they do not account for the search over functional forms either, so they are for ranking candidates, not a goodness-of-fit test.

### Ranking candidates

``` python
model.rank_candidates(by = 'AICc')
```

returns the candidates sorted by a metric, best first (p-values and R2 from high to low, everything else from low to high), keeping their numbers. Candidates whose re-optimization failed (`fallback_pysr`) are left out unless `exclude_fallback = False`.

## Recommendations

1. **Decide how you will choose the candidate before looking at the results**, preferably with a rule that penalizes complexity (AICc, BIC) or uses validation data, rather than the lowest Chi2/NDF or the highest p-value.
2. **Quote the goodness of fit on data that were not used to choose the candidate** (independent validation data or held-out points). If you cannot, `toys_full_pipeline()` reduces the bias of the in-sample p-value, but does not remove it.
3. **Before interpolating into a blinded region**, test the chosen form on a closure test that mimics the blinding: refit without a window of similar width in the sidebands, pass that window's data as `x_val`/`y_val`, and check the prediction and its uncertainty band there. Keep in mind that parameters held fixed in the re-optimization do not contribute to the band ([#77](https://github.com/hftsoi/symbolfit/issues/77)).
4. **Report how the candidate was chosen**: the rule, and how many runs and seeds you tried.

## Other caveats

- **Uncertainties:** the Chi2 and p-values are only meaningful with real uncertainties. With the default `y_up = y_down = 1`, set `fit_y_unc = False`.
- **`loss_weights`:** the fit then minimizes a weighted loss, while Chi2 still uses `y_up`/`y_down`.
- **Asymmetric uncertainties** are handled by choosing `y_up` or `y_down` by the sign of the residual, an approximation of the true likelihood.
- **Few counts per bin:** a Gaussian Chi2 is unreliable for bins with fewer than about 100 events ([#78](https://github.com/hftsoi/symbolfit/issues/78)). Validation data and toys do not help, because they assume Gaussian uncertainties too: with the usual asymmetric Poisson errors, all these p-values come out too high.
- **Parameter uncertainties** are scaled by sqrt(Chi2/NDF) in the re-optimization, which shrinks them for overfitted candidates ([#77](https://github.com/hftsoi/symbolfit/issues/77)).
