"""Google Directions provider requests."""

from typing import Dict, List, Optional

import requests


GOOGLE_DIRECTIONS_ENDPOINT = "https://maps.googleapis.com/maps/api/directions/json"


def call_google_directions(
    origin: str,
    dest: str,
    mode: str,
    api_key: str,
    alternatives: bool = False,
    waypoints: Optional[List[Dict]] = None,
) -> Dict:
    """Make a call to Google Directions API."""
    params = {
        "origin": origin,
        "destination": dest,
        "mode": mode,
        "key": api_key,
        "alternatives": "true" if alternatives else "false",
    }
    if waypoints:
        params["waypoints"] = "|".join(f"{w['lat']},{w['lng']}" for w in waypoints)

    try:
        resp = requests.get(GOOGLE_DIRECTIONS_ENDPOINT, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError):
        # A requests exception may embed the URL, including its API key.
        raise RuntimeError("Google Directions request failed.") from None
    if data.get("status") != "OK":
        raise RuntimeError(
            f"Directions error: {data.get('status')} - {data.get('error_message')}"
        )
    return data
