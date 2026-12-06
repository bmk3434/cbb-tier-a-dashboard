"""Offline runtime and frozen-model parity checks; never requests provider data."""
import argparse
import hashlib
import json
import math
import platform
import warnings
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON_VERSION = "3.12.16"
MODEL_FILES = ("cbb_spread_model_v4.joblib", "cbb_totals_model_v1.b64",
               "cbb_totals_model_v1_spec.json", "cbb_totals_model_v2_challenger.json",
               "cbb_totals_model_v3_challenger.json")
ATOL = 1e-9


def verify_runtime():
    expected = dict(line.strip().split("==") for line in
                    (ROOT / "requirements.txt").read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith("#"))
    if platform.python_version() != PYTHON_VERSION:
        raise RuntimeError(f"Python version mismatch: {platform.python_version()} != {PYTHON_VERSION}")
    actual = {name: version(name) for name in expected}
    if actual != expected:
        raise RuntimeError(f"Dependency lock mismatch: expected {expected}; actual {actual}")
    print("CBB_RUNTIME_LOCK_OK", json.dumps({"python": PYTHON_VERSION, **actual}, sort_keys=True))


def snapshot(legacy=False):
    import numpy as np
    import joblib
    from scipy.stats import norm
    from sklearn.exceptions import InconsistentVersionWarning
    import cbb_tierA_scanner as sc

    # In the production environment any pickle version mismatch is fatal.
    with warnings.catch_warnings():
        warnings.simplefilter("default" if legacy else "error", InconsistentVersionWarning)
        ats = joblib.load(sc.MODEL_PATH)
        totals, tf = sc.load_totals_model()
    v2, v3 = sc.load_totals_v2_spec(), sc.load_totals_v3_spec()
    sigma = float(ats["probability_sigma"])
    assert math.isfinite(sigma) and sigma > 0
    result = {"hashes": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in MODEL_FILES},
              "models": {}}

    for name, model, features, threshold in (
        ("ats", ats["regressor"], ats["features"], 1.75),
        ("totals", totals, tf, 2.0),
    ):
        # Frozen pipelines: median imputer -> standard scaler -> ridge.
        # Synthetic probes only: no redistribution of historical provider data.
        imputer, scaler, ridge = [step for _, step in model.steps]
        med = np.asarray(imputer.statistics_, dtype=float)
        mean = np.asarray(scaler.mean_, dtype=float)
        scale = np.asarray(scaler.scale_, dtype=float)
        coef = np.asarray(ridge.coef_, dtype=float).reshape(-1)
        intercept = float(ridge.intercept_)
        assert len(features) == len(med) == len(mean) == len(scale) == len(coef)
        assert np.isfinite(med).all() and np.isfinite(scale).all() and (scale > 0).all()
        rng = np.random.default_rng(20261206)
        cases = [med.copy(), mean.copy(), np.full(len(med), np.nan)]
        for i in range(160):
            x = med + rng.normal(0, 0.7, len(med)) * scale
            if i % 3 == 0:
                x[i % len(x)] = np.nan
            if i % 7 == 0:
                x[::4] = np.nan
            cases.append(x)
        # Probe both sides of every frozen qualification threshold, as well as
        # the medium/high edge buffers, without a rounding ambiguity at equality.
        k = int(np.argmax(np.abs(coef)))
        assert abs(coef[k]) > 0
        for edge in (0, threshold, threshold + 0.5, threshold + 1):
            for sign in (-1, 1):
                for delta in (-1e-6, 1e-6):
                    x = mean.copy()
                    target = sign * edge + delta
                    x[k] += (target - intercept) / coef[k] * scale[k]
                    cases.append(x)
        predictions = []
        for i, x in enumerate(cases):
            with warnings.catch_warnings():
                # The scanner deliberately supplies ordered arrays; feature names
                # are enforced by bundle/spec order and shape, not this warning.
                warnings.filterwarnings("ignore", message="X does not have valid feature names")
                value = float(model.predict(x.reshape(1, -1))[0])
            analytic = float(intercept + np.dot((np.where(np.isnan(x), med, x) - mean) / scale, coef))
            if not math.isfinite(value) or not math.isclose(value, analytic, rel_tol=0, abs_tol=ATOL):
                raise AssertionError(f"{name} case {i}: pipeline/linear reference mismatch")
            buffer = abs(value) - threshold
            grade = "HIGH" if buffer >= 1 else "MEDIUM" if buffer >= .5 else "LOW" if buffer >= 0 else "PASS"
            row = {"edge": value, "side": "positive" if value >= 0 else "negative", "grade": grade}
            if name == "ats":
                row["probability"] = float(norm.cdf(value / sigma))
                row["qualifies"] = [abs(value) >= threshold and (line if value >= 0 else -line) >= 4
                                    for line in (-6.5, -4.0, -3.5, 3.5, 4.0, 6.5)]
            else:
                row["qualifies"] = abs(value) >= threshold
                fv = dict(zip(features, x))
                row["v2"] = sc.predict_totals_v2(fv, v2)
                row["v3"] = sc.predict_totals_v3(fv, v3)
            predictions.append(row)
        result["models"][name] = {"features": list(features), "rows": predictions}
    return result


def compare(old, new):
    if old["hashes"] != new["hashes"]:
        raise AssertionError("Frozen model artifacts changed between environments")
    maxima = {}
    for name, before in old["models"].items():
        after = new["models"][name]
        if before["features"] != after["features"] or len(before["rows"]) != len(after["rows"]):
            raise AssertionError("Feature order or fixture count mismatch")
        maximum = 0.0
        for i, (a, b) in enumerate(zip(before["rows"], after["rows"])):
            assert a.keys() == b.keys()
            for key in a:
                if key in ("edge", "probability", "v2", "v3"):
                    diff = abs(a[key] - b[key])
                    if not math.isfinite(diff) or diff > ATOL:
                        raise AssertionError(f"{name} {i} {key}: {a[key]} != {b[key]}")
                    maximum = max(maximum, diff)
                elif a[key] != b[key]:
                    raise AssertionError(f"{name} {i} {key}: decision changed")
        maxima[name] = {"cases": len(before["rows"]), "max_abs_difference": maximum}
    print("CBB_DEPENDENCY_PARITY_OK", json.dumps(maxima, sort_keys=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["verify", "snapshot", "compare"])
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    if args.mode == "verify":
        verify_runtime()
        s = snapshot()
        print("CBB_FROZEN_MODEL_REFERENCE_OK", {k: len(v["rows"]) for k, v in s["models"].items()})
    elif args.mode == "snapshot":
        if not args.legacy:
            verify_runtime()
        Path(args.paths[0]).write_text(json.dumps(snapshot(args.legacy), allow_nan=False))
    else:
        compare(*(json.loads(Path(p).read_text()) for p in args.paths))


if __name__ == "__main__":
    main()
