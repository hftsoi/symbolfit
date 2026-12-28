"""
Calibration study: how optimistic is the in-sample p-value of a chosen candidate?

Toys where the model is correct: each toy has data generated from a known function with
Gaussian uncertainties, and an independent validation dataset at the same x. On each toy,
SymbolFit runs the full PySR search, a candidate is chosen by an automated rule, and its
in-sample p-value is compared with its p-value on the validation data. If the p-values
were honest, both would be uniformly distributed between 0 and 1.

Each toy is a full PySR search, so run the toys in batches, e.g. in parallel:

    python examples/gof_calibration.py run --first-toy 0 --n-toys 10 --output gof_toys/toys_0.csv
    python examples/gof_calibration.py run --first-toy 10 --n-toys 10 --output gof_toys/toys_1.csv
    ...

then plot all batches together:

    python examples/gof_calibration.py plot gof_toys/toys_*.csv --output pvalues.png

Results are in docs/demo/gof_calibration.md.
"""

import argparse
import contextlib
import io
import os
import tempfile

import numpy as np
import pandas as pd

# Known function and dataset: 40 points of a falling spectrum with sqrt(y) uncertainties.
N = 40
X = np.linspace(0.0, 1.0, N)


def truth(x):
    return 50.0 * np.exp(-4.0 * x) + 5.0


SIGMA = np.sqrt(truth(X))

# Automated rules choosing one candidate per toy: column whose best value wins.
SELECTIONS = {"lowest Chi2/NDF": "Chi2/NDF", "lowest AICc": "AICc"}


def make_pysr_config():
    from pysr import PySRRegressor

    return PySRRegressor(
        model_selection="accuracy",
        niterations=100,
        binary_operators=["+", "*", "/"],
        unary_operators=["exp"],
        elementwise_loss="loss(y, y_pred, weights) = (y - y_pred)^2 * weights",
        progress=False,
        verbosity=0,
    )


def run(first_toy, n_toys, seed, output):
    from symbolfit.gof import select_candidate
    from symbolfit.symbolfit import SymbolFit

    output = os.path.abspath(output)
    os.makedirs(os.path.dirname(output), exist_ok=True)

    # SymbolFit.fit() writes temporary PySR files to the working directory.
    os.chdir(tempfile.mkdtemp())

    rows = []
    for i in range(first_toy, first_toy + n_toys):
        rng = np.random.default_rng([seed, i])
        y = truth(X) + rng.normal(0.0, SIGMA)
        y_val = truth(X) + rng.normal(0.0, SIGMA)

        model = SymbolFit(
            x=list(X),
            y=list(y),
            y_up=list(SIGMA),
            y_down=list(SIGMA),
            pysr_config=make_pysr_config(),
            max_complexity=20,
            input_rescale=True,
            scale_y_by="mean",
            random_seed=seed + i,
            y_val=list(y_val),
            y_up_val=list(SIGMA),
            y_down_val=list(SIGMA),
        )

        with contextlib.redirect_stdout(io.StringIO()):
            model.fit()

        fc = model.func_candidates
        row = {
            "Toy": i,
            "Num candidates": len(fc),
            "Num partial_fixed": int((fc["ROF status"] == "partial_fixed").sum()),
            "Num fallback_pysr": int((fc["ROF status"] == "fallback_pysr").sum()),
        }

        for label, metric in SELECTIONS.items():
            chosen = select_candidate(fc, metric)
            c = fc.loc[chosen]
            row[f"{label}: equation"] = c["Parameterized equation, unscaled"]
            row[f"{label}: Num params"] = c["Num params"]
            row[f"{label}: p-value"] = c["p-value"]
            row[f"{label}: p-value (validation)"] = c["p-value (validation)"]

        rows.append(row)
        pd.DataFrame(rows).to_csv(output, index=False)
        print(f"toy {i} done", flush=True)


def summarize(p):
    from scipy.stats import kstest

    return {
        "mean": np.mean(p),
        "fraction > 0.9": np.mean(p > 0.9),
        "fraction < 0.05": np.mean(p < 0.05),
        "KS test p-value (uniform)": kstest(p, "uniform").pvalue,
    }


def plot(inputs, output):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    toys = pd.concat([pd.read_csv(path) for path in inputs], ignore_index=True)

    fig, axes = plt.subplots(1, len(SELECTIONS), figsize=(5 * len(SELECTIONS), 4), sharey=True)
    bins = np.linspace(0, 1, 11)
    table = []

    for ax, label in zip(axes, SELECTIONS):
        for kind, color in [("p-value", "tab:red"), ("p-value (validation)", "tab:blue")]:
            p = toys[f"{label}: {kind}"].dropna().to_numpy()
            name = "in-sample" if kind == "p-value" else "validation"
            ax.hist(p, bins=bins, histtype="step", linewidth=2, color=color, label=f"{name} p-value")
            table.append({"Selection": label, "p-value": name, **summarize(p)})

        ax.axhline(len(toys) / (len(bins) - 1), color="grey", linestyle="dashed", label="uniform")
        ax.set_title(f"Candidate with the {label}")
        ax.set_xlabel("p-value of the chosen candidate")

    axes[0].set_ylabel(f"Toys (of {len(toys)})")
    axes[0].legend(loc="upper center")
    plt.tight_layout()
    plt.savefig(output, dpi=120)

    print(pd.DataFrame(table).to_markdown(index=False, floatfmt=".3g"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser("run", help="run a batch of toys")
    run_parser.add_argument("--first-toy", type=int, default=0)
    run_parser.add_argument("--n-toys", type=int, default=10)
    run_parser.add_argument("--seed", type=int, default=2025)
    run_parser.add_argument("--output", required=True)

    plot_parser = commands.add_parser("plot", help="plot the p-values of all batches")
    plot_parser.add_argument("inputs", nargs="+")
    plot_parser.add_argument("--output", required=True)

    args = parser.parse_args()
    if args.command == "run":
        run(args.first_toy, args.n_toys, args.seed, args.output)
    else:
        plot(args.inputs, args.output)
