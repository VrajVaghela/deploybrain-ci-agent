"""The classifier seam: an error window becomes a category and a confidence.

The gate lives in the Route, not here. This module only reports what the model
saw and how sure it was.
"""

import os
from functools import lru_cache
from pathlib import Path

import joblib

from deploybrain.contracts import CleanedLog, Route

# These three must equal the worker's ports.mode, ports.model_version and
# ports.threshold, or check_route refuses the incident. build_ports imports
# them from here so the two can never drift apart.
MODE = "ml"
MODEL_VERSION = "lgbm-tfidf-v1"
THRESHOLD = 0.75

ROOT = Path(__file__).resolve().parents[3]
PILOT_MODEL = ROOT / "ml" / "classifier.joblib"


def _model_path() -> Path:
    configured = os.getenv("CLASSIFIER_PATH")
    if not configured:
        return PILOT_MODEL
    path = Path(configured)
    return path if path.is_absolute() else ROOT / path


@lru_cache(maxsize=2)
def _model(path: Path):
    # Load only the selected local artifact. Offline workers never consult
    # CLASSIFIER_PATH, including at module import.
    return joblib.load(path)

# The ten classes the model was trained on, against the six the worker
# documents. Anything without a documented counterpart is reported as "other",
# which is ineligible and routes to a person.
LABEL_MAP = {
    "TEST_FAILURE": "test_failure",
    "COMPILATION_ERROR": "compilation_error",
    "DEPENDENCY_CONFLICT": "dependency_conflict",
    "ENV_CONFIG_MISMATCH": "environment_misconfiguration",
    "OOM": "out_of_memory",
    "DEPLOY_FAILURE": "other",
    "DOCKER_BUILD": "other",
    "INFRA_ACCESS": "other",
    "LINT_FORMAT": "other",
    "OTHER": "other",
}

ELIGIBLE = frozenset({"test_failure", "compilation_error"})


def classify(window_text: str, *, model_path: Path | None = None) -> tuple[str, float | None]:
    """One category and its probability. No marker found means no opinion.

    The argument is extract_error_window output, never a raw log: the model
    was fitted on windows and scores a whole log as noise.
    """
    if not window_text or not window_text.strip():
        return ("other", None)
    clf = _model(model_path or _model_path())
    proba = clf.predict_proba([window_text])[0]
    best = int(proba.argmax())
    return (LABEL_MAP.get(clf.classes_[best], "other"), float(proba[best]))


def build_route(log: CleanedLog, window: str, *, model_path: Path | None = None) -> Route:
    """The routing decision for one incident.

    `window` is extract_error_window's own output, not `log.text`: the worker's
    copy is truncated and stripped to its text limit, while the model has to
    see what it was trained on.

    A reason the worker recognises decides how it reports the stop. `None` on
    an ineligible route is deliberate — it becomes `class_review_only`, the
    right answer for a failure classified correctly but outside the two
    categories the agent may attempt.
    """
    category, confidence = (
        classify(window) if model_path is None else classify(window, model_path=model_path)
    )
    if category in ELIGIBLE and confidence is not None and confidence >= THRESHOLD:
        eligible, reason = True, None
    elif confidence is None:
        eligible, reason = False, "ambiguous_failure"
    elif category not in ELIGIBLE:
        eligible, reason = False, None
    else:
        eligible, reason = False, "low_confidence"
    return Route(
        incident_id=log.incident_id,
        mode=MODE,
        category=category,
        confidence=confidence,
        threshold=THRESHOLD,
        model_version=MODEL_VERSION,
        evidence_ids=log.evidence_ids,
        eligible=eligible,
        reason=reason,
    )
