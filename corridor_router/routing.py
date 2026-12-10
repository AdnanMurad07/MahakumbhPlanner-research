"""Generate candidates and select one inbound and one outbound route."""

import os
from typing import Dict, List, Optional, Tuple

import polyline

from .directions import call_google_directions
from .geometry import compute_overlap_metrics, polyline_to_linestring_m
from .sites import DETOUR_WAYPOINTS, ENTRY_ZONES, EVENT_GATES


def generate_candidates_using_google(
    source: Dict,                          # entry zone
    destination: Dict,                     # event gate
    mode: str = "driving",
    k_extra_waypoints: int = 2,
    api_key: Optional[str] = None,
    direction: str = "entry",
    lateral_offsets: Optional[List[float]] = None,
) -> List[Dict]:
    """Generate route candidates using Google Directions API.

    Args:
        source:            Entry zone dict (id, lat, lng, cap, …)
        destination:       Event gate dict (id, lat, lng, cap, …)
        mode:              Transportation mode ('driving', 'walking', …)
        k_extra_waypoints: Number of lateral nudge waypoints to try.
        api_key:           Google Maps API key.
        direction:         'entry' (source→destination) or 'exit' (destination→source).
        lateral_offsets:   Degree offsets applied to mid-point for route diversity.

    Returns:
        List of candidate route dicts.
    """
    if api_key is None:
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError("No Google API key available (set GOOGLE_API_KEY env var)")

    if direction == "entry":
        origin = f"{source['lat']},{source['lng']}"
        dest   = f"{destination['lat']},{destination['lng']}"
    else:
        origin = f"{destination['lat']},{destination['lng']}"
        dest   = f"{source['lat']},{source['lng']}"

    candidates = []

    # Base call with route alternatives
    data = call_google_directions(origin, dest, mode, api_key, alternatives=True)
    for ridx, route in enumerate(data["routes"]):
        leg = route["legs"][0]
        candidates.append({
            "id":                 f"g_{source['id']}_{destination['id']}_base_{ridx}",
            "polyline":           route["overview_polyline"]["points"],
            "duration_s":         leg["duration"]["value"],
            "distance_m":         leg["distance"]["value"],
            "overlap_with_others": 0.0,
            "direction":           direction,
        })

    # Waypoint nudges to generate topologically diverse alternatives
    if lateral_offsets is None:
        lateral_offsets = [0.0, 0.001, -0.001]

    for i in range(1, k_extra_waypoints + 1):
        t = i / (k_extra_waypoints + 1.0)
        mid_lat = source["lat"] + (destination["lat"] - source["lat"]) * t
        mid_lng = source["lng"] + (destination["lng"] - source["lng"]) * t
        for off in lateral_offsets:
            wp = [{"lat": mid_lat + off, "lng": mid_lng - off}]
            try:
                data2 = call_google_directions(
                    origin, dest, mode, api_key, alternatives=False, waypoints=wp
                )
                for ridx, route in enumerate(data2["routes"]):
                    leg = route["legs"][0]
                    candidates.append({
                        "id":                 f"g_{source['id']}_{destination['id']}_nudge_{i}_{ridx}",
                        "polyline":           route["overview_polyline"]["points"],
                        "duration_s":         leg["duration"]["value"],
                        "distance_m":         leg["distance"]["value"],
                        "overlap_with_others": 0.0,
                        "direction":           direction,
                    })
            except Exception as e:
                print("nudge failed:", e)

    return candidates


def generate_entry_exit_candidates_with_waypoints(
    source: Dict,
    destination: Dict,
    mode: str = "driving",
    api_key: Optional[str] = None,
) -> Dict:
    """Take the provider's first inbound result as a reference, then rank exit detours."""
    if api_key is None:
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError("No Google API key available (set GOOGLE_API_KEY env var)")

    # ── Entry route (direct) ──────────────────────────────────────────────────
    entry_origin = f"{source['lat']},{source['lng']}"
    entry_dest   = f"{destination['lat']},{destination['lng']}"
    entry_data   = call_google_directions(entry_origin, entry_dest, mode, api_key, alternatives=True)

    best_entry_raw = entry_data["routes"][0]
    entry_leg      = best_entry_raw["legs"][0]
    entry_candidate = {
        "id":                 f"entry_{source['id']}_{destination['id']}",
        "polyline":           best_entry_raw["overview_polyline"]["points"],
        "duration_s":         entry_leg["duration"]["value"],
        "distance_m":         entry_leg["distance"]["value"],
        "overlap_with_others": 0.0,
        "direction":           "entry",
    }

    # ── Exit candidates (via detour waypoints) ───────────────────────────────
    exit_origin  = f"{destination['lat']},{destination['lng']}"
    exit_dest    = f"{source['lat']},{source['lng']}"
    exit_candidates = []
    entry_line   = polyline_to_linestring_m(entry_candidate["polyline"])

    for i, waypoint in enumerate(DETOUR_WAYPOINTS):
        try:
            exit_data = call_google_directions(
                exit_origin, exit_dest, mode, api_key, alternatives=False,
                waypoints=[{"lat": waypoint["lat"], "lng": waypoint["lng"]}],
            )
            exit_route = exit_data["routes"][0]
            exit_leg   = exit_route["legs"][0]
            exit_cand  = {
                "id":                 f"exit_{source['id']}_{destination['id']}_wp{i}",
                "polyline":           exit_route["overview_polyline"]["points"],
                "duration_s":         exit_leg["duration"]["value"],
                "distance_m":         exit_leg["distance"]["value"],
                "overlap_with_others": 0.0,
                "direction":           "exit",
                "waypoint_index":      i,
            }
            exit_line   = polyline_to_linestring_m(exit_cand["polyline"])
            metrics     = compute_overlap_metrics(entry_line, exit_line, buffer_m=2.5)
            exit_cand["overlap_with_entry"] = metrics["normalized_overlap"]
            exit_cand["overlap_meters"]     = metrics["inter_m"]
            exit_candidates.append(exit_cand)
        except Exception as e:
            print(f"Failed to generate exit route via detour waypoint {i}: {e}")
            continue

    # ── Select exit route with minimum overlap ────────────────────────────────
    if exit_candidates:
        best_exit = min(exit_candidates, key=lambda x: x["overlap_with_entry"])
    else:
        # Fallback: direct reverse route
        exit_data = call_google_directions(exit_origin, exit_dest, mode, api_key, alternatives=True)
        best_exit_raw = exit_data["routes"][0]
        ex_leg = best_exit_raw["legs"][0]
        best_exit = {
            "id":                 f"exit_{source['id']}_{destination['id']}_direct",
            "polyline":           best_exit_raw["overview_polyline"]["points"],
            "duration_s":         ex_leg["duration"]["value"],
            "distance_m":         ex_leg["distance"]["value"],
            "overlap_with_others": 0.0,
            "direction":           "exit",
            "waypoint_index":      -1,
        }
        exit_line = polyline_to_linestring_m(best_exit["polyline"])
        metrics   = compute_overlap_metrics(entry_line, exit_line, buffer_m=2.5)
        best_exit["overlap_with_entry"] = metrics["normalized_overlap"]
        best_exit["overlap_meters"]     = metrics["inter_m"]

    return {
        "entry": entry_candidate,
        "exit":  best_exit,
        "overlap_metrics": {
            "normalized_overlap": best_exit["overlap_with_entry"],
            "overlap_meters":     best_exit["overlap_meters"],
        },
    }


def find_optimal_entry_route(
    source: Dict,
    destination: Dict,
    exit_route: Dict,
    mode: str = "driving",
    api_key: Optional[str] = None,
) -> Tuple[Dict, float]:
    """Find the entry route with minimum corridor overlap against a given exit route.

    Returns a tuple (best_entry_candidate, min_overlap_score).
    """
    entry_candidates = generate_candidates_using_google(
        source, destination, mode=mode, k_extra_waypoints=2, direction="entry", api_key=api_key
    )
    exit_line   = polyline_to_linestring_m(exit_route["polyline"])
    best_entry  = None
    min_overlap = float("inf")

    for candidate in entry_candidates:
        entry_line     = polyline_to_linestring_m(candidate["polyline"])
        metrics        = compute_overlap_metrics(entry_line, exit_line, buffer_m=2.5)
        overlap_score  = metrics["normalized_overlap"]
        if overlap_score < min_overlap:
            min_overlap = overlap_score
            best_entry  = candidate
            best_entry["overlap_with_exit"] = overlap_score

    return best_entry, min_overlap


def generate_combined_routes(
    source_id: int,
    destination_id: int,
    mode: str = "driving",
    api_key: Optional[str] = None,
) -> Dict:
    """Select the lowest-overlap exit, refine entry, and return GeoJSON and metrics."""
    source      = next((p for p in ENTRY_ZONES if p["id"] == source_id),      None)
    destination = next((g for g in EVENT_GATES   if g["id"] == destination_id), None)

    if not source or not destination:
        raise ValueError(f"Source id={source_id} or Destination id={destination_id} not found")

    # Generate exit routes via detour waypoints first
    waypoint_result = generate_entry_exit_candidates_with_waypoints(
        source, destination, mode=mode, api_key=api_key
    )
    exit_candidate = waypoint_result["exit"]

    # Find entry route that minimises overlap with the chosen exit route
    best_entry, min_overlap = find_optimal_entry_route(
        source, destination, exit_candidate, mode=mode, api_key=api_key
    )

    if not best_entry:
        raise RuntimeError("No entry route could be generated")

    def candidate_to_geojson(candidate: Dict, is_entry: bool = True) -> Dict:
        coords     = polyline.decode(candidate["polyline"])
        coords_geo = [[lng, lat] for lat, lng in coords]
        return {
            "type":     "Feature",
            "geometry": {"type": "LineString", "coordinates": coords_geo},
            "properties": {
                "rid":           candidate["id"],
                "source_id":     source_id,
                "destination_id": destination_id,
                "flow":          1.0,
                "duration_s":    candidate["duration_s"],
                "distance_m":    candidate["distance_m"],
                "unit_cost":     candidate["duration_s"],
                "overlap_score": candidate.get("overlap_with_others", 0.0),
                "direction":     "entry" if is_entry else "exit",
            },
        }

    entry_feature = candidate_to_geojson(best_entry,      is_entry=True)
    exit_feature  = candidate_to_geojson(exit_candidate,  is_entry=False)

    return {
        "status":        "ok",
        "entry_routes":  1,
        "exit_routes":   1,
        "overlap_metrics": {
            "entry_exit_overlap":  min_overlap,
            "waypoint_overlap":    waypoint_result["overlap_metrics"]["normalized_overlap"],
        },
        "geojson": {
            "type":     "FeatureCollection",
            "features": [entry_feature, exit_feature],
        },
    }
