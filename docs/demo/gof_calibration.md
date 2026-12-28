# Goodness of fit after choosing a candidate: calibration study

This study shows why the in-sample p-value of a chosen candidate is optimistic, and that the p-value on independent validation data is not. See [goodness of fit and model selection](../gof.md) for the background and the tools.

## Setup

Toys where the model is correct: each toy has

- data from a known function, `y = 50 exp(-4x) + 5` at 40 points in `[0, 1]`, with Gaussian fluctuations of `sigma = sqrt(y)`;
- an independent validation dataset at the same x, with the same uncertainties.

On each toy, SymbolFit runs the full PySR search (operators `+`, `*`, `/`, `exp`; `niterations = 100`; `max_complexity = 20`; a fixed random seed per toy) on the data, with the validation data passed as `y_val`. Then a candidate is chosen by an automated rule, either the lowest Chi2/NDF or the lowest AICc, and its in-sample p-value and its p-value on the validation data are recorded. If these p-values were honest, both would be uniformly distributed between 0 and 1.

The study has 800 toys. The true function can be written with these operators, but the search does not always find it, as in a real analysis.

## Results

![image](notebooks/img/gof_calibration/pvalues.png)

| Chosen candidate | p-value | mean | fraction > 0.9 | fraction < 0.05 | KS test p-value (uniform) |
|---|---|---|---|---|---|
| lowest Chi2/NDF | in-sample | 0.612 | 0.188 | 0.021 | 2e-20 |
| lowest Chi2/NDF | validation | 0.386 | 0.051 | 0.156 | 9e-22 |
| lowest AICc | in-sample | 0.596 | 0.165 | 0.024 | 4e-16 |
| lowest AICc | validation | 0.402 | 0.062 | 0.146 | 2e-18 |
| *uniform (honest p-value)* | | *0.5* | *0.1* | *0.05* | |

- **The in-sample p-value of the chosen candidate is optimistic**, with either rule: it is above 0.9 in 17-19% of the toys instead of 10%, and below 0.05 in about 2% instead of 5%, so a goodness-of-fit test based on it would rarely reject the chosen function. Choosing by AICc rather than the lowest Chi2/NDF helps only a little.
- **The validation p-value is not optimistic; here it is pessimistic**: it is below 0.05 in about 15% of the toys. A diagnostic on 160 of the toys (candidate with the lowest AICc) shows two reasons:
    - The chosen function often differs noticeably from the true one: in 43% of the toys, its distance from the true function, the sum over points of `((f - truth) / sigma)^2`, is more than 3 times its number of floating parameters. The validation p-value is below 0.05 in 23% of those toys, and in 9% of the others. This is what validation data should detect, and what the in-sample p-value hides.
    - The uncertainty of the fitted function is underestimated. Parameters held fixed in the re-optimization have no uncertainty: the validation p-value is below 0.05 in 21% of the toys where the chosen candidate has fixed parameters, and in 11% of the others (part of this difference may come from their shapes rather than their uncertainties). LMFIT also scales the parameter uncertainties by sqrt(Chi2/NDF), which is below 1 for most chosen candidates; without that scaling, the fraction would be 12.5% instead of 15%. See [#77](https://github.com/hftsoi/symbolfit/issues/77).

So a small validation p-value means that the chosen function is wrong, or that its uncertainty band is too narrow. Both matter before using the function, e.g. to interpolate into a blinded region.

## Reproducing

The study is in [`examples/gof_calibration.py`](https://github.com/hftsoi/symbolfit/blob/main/examples/gof_calibration.py). Each toy is a full PySR search, so run the toys in parallel batches, then plot them together:

``` bash
for b in $(seq 0 15); do
    python examples/gof_calibration.py run --first-toy $((b*50)) --n-toys 50 --output gof_toys/toys_$b.csv &
done
wait
python examples/gof_calibration.py plot gof_toys/toys_*.csv --output pvalues.png
```
