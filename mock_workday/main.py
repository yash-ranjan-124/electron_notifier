"""Stand-in for a Workday tenant. Token and report endpoints arrive in Phase 2."""

from fastapi import FastAPI

app = FastAPI(title="Mock Workday")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
