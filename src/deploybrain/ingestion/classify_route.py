"""The classifier seam: an error window becomes a category and a confidence.

The gate lives in the Route, not here. This module only reports what the model
saw and how sure it was.
"""

import os
from pathlib import Path

import joblib

# These three must equal the worker's ports.mode, ports.model_version and
# ports.threshold, or check_route refuses the incident. build_ports imports
# them from here so the two can never drift apart.
MODE = "ml"
MODEL_VERSION = "lgbm-tfidf-v1"
THRESHOLD = 0.75

ROOT = Path(__file__).resolve().parents[3]


def _model_path() -> Path:
    configured = os.getenv("CLASSIFIER_PATH")
    if not configured:
        return ROOT / "ml" / "classifier.joblib"
    path = Path(configured)
    return path if path.is_absolute() else ROOT / path


_clf = joblib.load(_model_path())
_CLASSES = list(_clf.classes_)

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


def classify(window_text: str) -> tuple[str, float | None]:
    """One category and its probability. No marker found means no opinion.

    The argument is extract_error_window output, never a raw log: the model
    was fitted on windows and scores a whole log as noise.
    """
    if not window_text or not window_text.strip():
        return ("other", None)
    proba = _clf.predict_proba([window_text])[0]
    best = int(proba.argmax())
    return (LABEL_MAP.get(_CLASSES[best], "other"), float(proba[best]))
