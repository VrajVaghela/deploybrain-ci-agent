"""Retrieval of one workflow run's logs, concatenated exactly as the training set was."""

import io
import logging
import os
import zipfile

import httpx

logger = logging.getLogger("deploybrain.ingestion")

API = "https://api.github.com"
UNAVAILABLE = (404, 410)


def _client(timeout: float) -> httpx.Client:
    # The logs endpoint answers with a redirect to a signed URL, which must be
    # followed without the Authorization header. httpx drops it across origins.
    return httpx.Client(follow_redirects=True, timeout=timeout)


def concatenate(archive: bytes) -> str:
    """Every step log in filename order, joined into one string.

    Never key these by step name: several steps share a name, and a mapping
    keeps only the last, which is how the first attempt lost most of each log.
    """
    parts = []
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        for name in sorted(bundle.namelist()):
            if name.endswith(".txt"):
                parts.append(bundle.read(name).decode("utf-8", "ignore"))
    return "\n".join(parts)


def fetch_run_log(repo: str, run_id: int | str, *, timeout: float = 30.0) -> str:
    """The complete log of one run. An expired or absent archive reads as empty."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with _client(timeout) as client:
        response = client.get(f"{API}/repos/{repo}/actions/runs/{run_id}/logs", headers=headers)
    if response.status_code in UNAVAILABLE:
        logger.warning(
            "run log unavailable: repo=%s run_id=%s status=%d", repo, run_id, response.status_code
        )
        return ""
    response.raise_for_status()
    return concatenate(response.content)
