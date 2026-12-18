import hmac
import json
from hashlib import sha256
from pathlib import Path

import pytest

SECRET = "winter-hacks-test-secret"
SAMPLE = json.loads((Path(__file__).parent / "sample_workflow_run.json").read_text())


@pytest.fixture(autouse=True)
def configured_secret(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)


def signed(body: bytes, secret: str = SECRET) -> dict[str, str]:
    digest = hmac.new(secret.encode(), body, sha256).hexdigest()
    return {"X-Hub-Signature-256": "sha256=" + digest}
