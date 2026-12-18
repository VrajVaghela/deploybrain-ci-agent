import hmac
import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest

# pytest.ini puts src on the path; benchmark/ lives at the repository root.
ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

SECRET = "winter-hacks-test-secret"
SAMPLE = json.loads((Path(__file__).parent / "sample_workflow_run.json").read_text())


@pytest.fixture(autouse=True)
def configured_secret(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)


def signed(body: bytes, secret: str = SECRET) -> dict[str, str]:
    digest = hmac.new(secret.encode(), body, sha256).hexdigest()
    return {"X-Hub-Signature-256": "sha256=" + digest}
