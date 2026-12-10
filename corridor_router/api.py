"""FastAPI entry point for the corridor dashboard."""

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .experimental import router as experimental_router
from .routing import generate_combined_routes

load_dotenv(encoding="utf-8")
app = FastAPI(
    title="Event Corridor Router",
    description="Compare mapped inbound and outbound corridors for a Ujjain event-planning case.",
    version="2.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080", "http://127.0.0.1:8080", "null"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/health", tags=["Dashboard"])
def health():
    return {"status": "ok"}


@app.post("/generate_combined_routes", tags=["Dashboard"])
def generate_combined_routes_endpoint(body: dict[str, Any] = Body(...)):
    """Return the selected corridor pair, overlap indices and GeoJSON features."""
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="Set GOOGLE_API_KEY on the server.")
    parking_id = body.get("parking_id")
    ghat_id = body.get("ghat_id")
    mode = body.get("mode") or "driving"
    if not parking_id or not ghat_id:
        raise HTTPException(status_code=400, detail="Provide parking_id and ghat_id.")

    try:
        return generate_combined_routes(parking_id, ghat_id, mode=mode, api_key=api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid route endpoint or provider data.") from exc
    except Exception as exc:
        # The provider exception can include a credential-bearing request URL.
        raise HTTPException(status_code=502, detail="The routing provider did not return a usable pair.") from exc


app.include_router(experimental_router)
frontend = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=frontend, html=True), name="dashboard")
