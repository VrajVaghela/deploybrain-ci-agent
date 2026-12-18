"""The ingestion service. Reads never start work; only a verified delivery does."""

from fastapi import FastAPI

app = FastAPI(title="DeployBrain ingestion")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
