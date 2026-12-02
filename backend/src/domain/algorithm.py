"""Estimate the donor designation for umbrellas eligible for repair intake."""

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import number


SEED = 1552


def design(rows):
    return np.asarray([
        (r["broken_ribs"], r["matching_spares"], r["latch_fit_pct"], r["hinge_slack_mm"],
         max(0, r["broken_ribs"] - r["matching_spares"]) * (1 - r["latch_fit_pct"] / 100))
        for r in rows
    ])


def fit(rows):
    features = design(rows)
    scale = StandardScaler().fit(features)
    model = LogisticRegression(C=3.0, max_iter=500).fit(
        scale.transform(features), [r["was_donor"] for r in rows])
    return scale, model


def estimate(history, candidates):
    scale, model = fit(history)
    return model.predict_proba(scale.transform(design(candidates)))[:, 1]


def classify(probability, salvage_parts, threshold):
    if abs(probability - threshold) < 0.12:
        return "measure-fitting-again"
    if probability >= threshold and salvage_parts > 0:
        return "parts-donor"
    return "keep-for-repair"


def evaluate(rows, params):
    ordered = sorted(rows, key=lambda row: row["id"])
    history = [r for r in ordered if r["observed"]]
    pending = [r for r in ordered if not r["observed"]]
    labels = [r["was_donor"] for r in history]
    if min(np.bincount(labels, minlength=2)) < 10:
        raise ValueError("Provide at least ten completed umbrellas for each repair outcome.")
    if any(r["was_donor"] for r in pending):
        raise ValueError("Pending umbrellas must use zero for was_donor.")
    train, test = train_test_split(history, test_size=.25, random_state=SEED, stratify=labels)
    actual = [r["was_donor"] for r in test]
    holdout_raw = estimate(train, test)
    # Platt scaling fitted only on the held-out measurements calibrates the
    # probabilities that later drive the shift mis-disassembly risk budget.
    calibrator = LogisticRegression().fit(holdout_raw.reshape(-1, 1), actual)

    def calibrate(raw):
        return calibrator.predict_proba(np.asarray(raw, dtype=float).reshape(-1, 1))[:, 1]

    holdout_calibrated = calibrate(holdout_raw)
    scale, model = fit(history)
    candidates = pending or test
    if pending:
        raw = model.predict_proba(scale.transform(design(pending)))[:, 1]
        estimates = calibrate(raw)
    else:
        raw = holdout_raw
        estimates = holdout_calibrated
    records = []
    for row, probability, calibrated in zip(candidates, raw, estimates):
        recommendation = classify(calibrated, row["salvage_parts"], params.donor_threshold)
        records.append({
            "id": row["id"], "frame_family": row["frame_family"],
            "donor_probability": number(probability),
            "calibrated_donor_probability": number(calibrated),
            "recommendation": recommendation,
            "matched_requests": row["matched_requests"], "salvage_parts": row["salvage_parts"],
            "review": recommendation == "measure-fitting-again",
        })
    scorer = {
        "mean": [number(v) for v in scale.mean_],
        "scale": [number(v) for v in scale.scale_],
        "coef": [number(v) for v in model.coef_[0]],
        "intercept": number(model.intercept_[0]),
        "calibration": {"coef": number(calibrator.coef_[0][0]), "intercept": number(calibrator.intercept_[0])},
    }
    return {
        "metrics": {"holdout_donor_auc": number(roc_auc_score(actual, holdout_calibrated)),
                    "holdout_donor_brier": number(brier_score_loss(actual, holdout_raw)),
                    "holdout_donor_brier_calibrated": number(brier_score_loss(actual, holdout_calibrated))},
        "diagnostics": {"holdout_umbrellas": len(test), "threshold": params.donor_threshold,
                        "calibration": "platt-holdout",
                        "release_source": "pending" if pending else "held-out-replay"},
        "scorer": scorer,
        "records": records,
    }


def rescore(scorer, rows):
    """Calibrated donor probability for late-arriving measurement readings."""
    features = (design(rows) - np.asarray(scorer["mean"])) / np.asarray(scorer["scale"])
    with np.errstate(over="ignore"):
        raw = 1.0 / (1.0 + np.exp(-(features @ np.asarray(scorer["coef"]) + scorer["intercept"])))
        logit = scorer["calibration"]["coef"] * raw + scorer["calibration"]["intercept"]
        return 1.0 / (1.0 + np.exp(-logit))
