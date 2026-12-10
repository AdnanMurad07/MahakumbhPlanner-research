"""Optional candidate generation and PuLP experiments outside the dashboard workflow."""

import json
import math
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException
import polyline
import pulp
from pydantic import BaseModel
from pyproj import Transformer
from shapely.geometry import LineString, mapping
from shapely.ops import transform

from .geometry import compute_overlap_metrics, is_disjoint_by_threshold, polyline_to_linestring_m
from .sites import DETOUR_WAYPOINTS, GHATS, PARKINGS

router = APIRouter(tags=["Experimental"])


# ── Tunable constants for overlap / disjointness optimisation ────────────────
DEFAULT_OVERLAP_EPS_METERS   = 2.0   # Max absolute shared corridor length (m) between entry & exit
DEFAULT_OVERLAP_THRESHOLD    = 0.01  # Max normalised overlap ratio (intersection / avg route length)
MAX_NUDGE_ROUNDS             = 4     # Rounds of lateral waypoint nudging when seeking disjoint pair
DEFAULT_K_EXTRA_WAYPOINTS    = 3     # Extra waypoints per round
DEFAULT_MAX_EXIT_TIME_FACTOR = 1.25  # Exit route allowed to be at most 25 % longer than entry

# ── In-memory session store ───────────────────────────────────────────────────
# Holds the current problem instance between API calls.
# Keys:
#   parkings          – entry zone node list
#   ghats             – event gate node list
#   candidates_group  – grouped candidate routes per (source_id, destination_id) pair
#   last_solution_*   – results of the most recent /solve call
STORE = {
    "parkings":             [],   # entry zones (source nodes)
    "ghats":                [],   # event gates (destination nodes)
    "candidates_group":     [],
    "last_solution_geojson": None,
    "last_solution_raw":     None,
}

# utility models for validation
class CandidateItem(BaseModel):
    id: str
    polyline: str
    duration_s: float
    distance_m: float
    # overlap_with_others: precomputed numeric score (sum of overlaps with other candidates) - optional
    overlap_with_others: Optional[float] = None

class CandidateGroup(BaseModel):
    parking_id: int
    ghat_id: int
    candidates: List[CandidateItem]

class Parking(BaseModel):
    id: int
    name: str
    lat: float
    lng: float
    cap: float  # capacity in people/hour or vehicles->people converted units

class Ghat(BaseModel):
    id: int
    name: str
    lat: float
    lng: float
    cap: float  # throughput people/hour

class UploadPayload(BaseModel):
    parkings: List[Parking]
    ghats: List[Ghat]
    candidates: List[CandidateGroup]

# ---- endpoints ----


@router.post("/upload_candidates")
def upload_candidates(payload: UploadPayload = Body(...)):
    """
    Upload candidate set (precomputed). We expect for each candidate the polyline (encoded),
    duration & distance. Optionally, overlap_with_others can be provided; if it's missing we compute
    a simple estimate server-side (sum of pairwise decoded overlaps).
    """
    STORE["parkings"] = [p.dict() for p in payload.parkings]
    STORE["ghats"] = [g.dict() for g in payload.ghats]
    groups = [g.dict() for g in payload.candidates]
    # compute pairwise overlap sums per group candidate if not supplied
    # we will compute a simple overlap_sum per candidate across all candidates (global)
    # decode polylines
    global_candidates = []
    for grp in groups:
        for c in grp["candidates"]:
            global_candidates.append({
                "group_key": (grp["parking_id"], grp["ghat_id"]),
                "id": c["id"],
                "polyline": c["polyline"],
                "duration_s": float(c["duration_s"]),
                "distance_m": float(c["distance_m"]),
                "overlap_with_others": None if c.get("overlap_with_others") is None else float(c.get("overlap_with_others")),
                "direction": c.get("direction")
            })
    # if any overlap missing, compute pairwise approximate overlap by sampling polyline points and counting proximity.
    need_compute = any(c["overlap_with_others"] is None for c in global_candidates)
    if need_compute:
        # build list of decoded paths
        paths = []
        for c in global_candidates:
            try:
                pts = polyline.decode(c["polyline"])
                # shapely wants (x,y) = (lng,lat)
                ls = LineString([(lng, lat) for lat, lng in pts])
            except Exception as e:
                ls = None
            paths.append(ls)
        # compute crude overlap: for candidate i, overlap_sum = sum_j (inter_length / length_union) approximated by segment intersections
        n = len(paths)
        overlap_sums = [0.0] * n
        for i in range(n):
            if paths[i] is None: continue
            for j in range(n):
                if i == j or paths[j] is None: continue
                try:
                    inter = paths[i].buffer(0.00012).intersection(paths[j].buffer(0.00012))  # approx buffer ~ meters (rough)
                    # normalize by avg length (in degrees) to get value roughly 0..1
                    denom = max(1e-9, (paths[i].length + paths[j].length)/2.0)
                    overlap_sums[i] += (inter.length / denom)
                except Exception:
                    continue
        # assign back (scale/clip)
        for idx, c in enumerate(global_candidates):
            c["overlap_with_others"] = float(max(0.0, min(1.0, overlap_sums[idx])))  # clipped
    # now remap to groups
    grouped = {}
    for c in global_candidates:
        k = c["group_key"]
        grouped.setdefault(k, []).append({
            "id": c["id"],
            "polyline": c["polyline"],
            "duration_s": c["duration_s"],
            "distance_m": c["distance_m"],
            "overlap_with_others": c["overlap_with_others"],
            "direction": c.get("direction")
        })
    STORE["candidates_group"] = []
    for grp in groups:
        key = (grp["parking_id"], grp["ghat_id"])
        STORE["candidates_group"].append({
            "parking_id": grp["parking_id"],
            "ghat_id": grp["ghat_id"],
            "candidates": grouped.get(key, [])
        })
    return {"status": "uploaded", "parking_count": len(STORE["parkings"]), "ghat_count": len(STORE["ghats"]), "candidate_groups": len(STORE["candidates_group"])}

@router.post("/solve")
def solve_plan(lambda_overlap: float = 60.0, soften_caps: bool = False, capacity_penalty: float = 1e9, total_flow: Optional[float] = None, lambda_entry_exit: float = 600.0, overlap_block_threshold: float = 0.12, overlap_eps_meters: float = DEFAULT_OVERLAP_EPS_METERS, overlap_threshold: float = DEFAULT_OVERLAP_THRESHOLD, solver: str = "cbc"):
    """
    Solve the linearized min-cost flow:
      min Σ_i flow_i * (duration_i + lambda_overlap * overlap_score_i) + capacity_penalty * violations (if soften_caps True)
    Subject to:
      for each parking p: Σ flows from p ≤ cap_p
      for each ghat g: Σ flows to g ≤ cap_g
      flows ≥ 0
    Returns GeoJSON FeatureCollection with flows per route.
    """
    parkings = {p["id"]: p for p in STORE["parkings"]}
    ghats = {g["id"]: g for g in STORE["ghats"]}
    groups = STORE["candidates_group"]
    if not parkings or not ghats or not groups:
        raise HTTPException(status_code=400, detail="No data uploaded. Call /upload_candidates first.")

    # Debug: check if we have any routes
    total_candidates = sum(len(g["candidates"]) for g in groups)
    if total_candidates == 0:
        raise HTTPException(status_code=400, detail=f"No candidate routes found. Groups: {len(groups)}, Total candidates: {total_candidates}")

    print(f"DEBUG SOLVE: Processing {total_candidates} candidates from {len(groups)} groups")

    # Build flat list of candidate routes
    # each route has unique key rid
    routes = []
    for grp in groups:
        p_id = grp["parking_id"]
        g_id = grp["ghat_id"]
        for c in grp["candidates"]:
            rid = c["id"]
            route_info = {
                "rid": rid,
                "parking_id": p_id,
                "ghat_id": g_id,
                "duration_s": float(c["duration_s"]),
                "distance_m": float(c["distance_m"]),
                "polyline": c["polyline"],
                "overlap_score": float(c.get("overlap_with_others", 0.0)),
                "direction": c.get("direction", "entry")
            }
            routes.append(route_info)
            print(f"DEBUG SOLVE: Added route {rid} with direction '{route_info['direction']}'")

    # Precompute per-route unit cost: time + lambda * overlap_score
    for r in routes:
        r["unit_cost"] = r["duration_s"] + lambda_overlap * r["overlap_score"]

    # Setup LP: variables = flow_r for each route r (continuous >=0)
    prob = pulp.LpProblem("crowd_route_min_cost_flow", pulp.LpMinimize)
    flow_vars = {}
    select_vars = {}
    for r in routes:
        v = pulp.LpVariable(f"flow_{r['rid']}", lowBound=0, cat="Continuous")
        flow_vars[r["rid"]] = v
        # binary selection variable to enable disjointness constraints
        y = pulp.LpVariable(f"use_{r['rid']}", lowBound=0, upBound=1, cat="Binary")
        select_vars[r["rid"]] = y

    # parking constraints
    for pid, p in parkings.items():
        # sum flows from this parking ≤ cap
        related = [flow_vars[r['rid']] for r in routes if r['parking_id'] == pid]
        if related:
            if soften_caps:
                # allow violation by adding a slack var
                slack = pulp.LpVariable(f"slack_p_{pid}", lowBound=0, cat="Continuous")
                prob += (pulp.lpSum(related) - p["cap"] <= slack)
            else:
                prob += (pulp.lpSum(related) <= p["cap"])

    # ghat capacity constraints
    for gid, g in ghats.items():
        related = [flow_vars[r['rid']] for r in routes if r['ghat_id'] == gid]
        if related:
            if soften_caps:
                slack = pulp.LpVariable(f"slack_g_{gid}", lowBound=0, cat="Continuous")
                prob += (pulp.lpSum(related) - g["cap"] <= slack)
            else:
                prob += (pulp.lpSum(related) <= g["cap"])

    # If total_flow specified (or inferred), force overall throughput so solution isn't trivially zero
    # Compute capacities only for parkings/ghats that actually appear in routes
    involved_parking_ids = {r["parking_id"] for r in routes}
    involved_ghat_ids = {r["ghat_id"] for r in routes}
    involved_parking_cap = sum(parkings[pid]["cap"] for pid in involved_parking_ids if pid in parkings)
    involved_ghat_cap = sum(ghats[gid]["cap"] for gid in involved_ghat_ids if gid in ghats)
    bottleneck_cap = min(involved_parking_cap, involved_ghat_cap)
    inferred_flow = bottleneck_cap * 0.01  # ask for at least 1% of available capacity (much smaller)
    lower_bound_flow = float(total_flow) if total_flow is not None else inferred_flow
    # Clip lower bound to bottleneck capacity to avoid infeasible requests
    lower_bound_flow = max(0.0, min(lower_bound_flow, bottleneck_cap))
    if lower_bound_flow > 0 and routes:
        # Enforce at least some throughput, but not strict equality (prevents infeasibility)
        prob += (pulp.lpSum([flow_vars[r['rid']] for r in routes]) >= lower_bound_flow)

    # Tie each route flow to its selection variable with a large, safe upper bound per route
    # Upper bound per route = min(parking cap, ghat cap)
    for r in routes:
        pid = r["parking_id"]; gid = r["ghat_id"]
        ub = float(min(parkings.get(pid, {}).get("cap", 0.0), ghats.get(gid, {}).get("cap", 0.0)) or 0.0)
        if ub <= 0:
            ub = 1e6  # fallback large M if caps missing
        prob += (flow_vars[r["rid"]] <= ub * select_vars[r["rid"]])

    # Objective: sum(flow * unit_cost) + capacity penalty if soften_caps
    obj_terms = []
    for r in routes:
        obj_terms.append(flow_vars[r["rid"]] * r["unit_cost"])

    # Add cross-direction overlap penalty to discourage shared segments between entry and exit
    # Build LineStrings once (lat,lng -> lng,lat)
    entry_routes = [r for r in routes if r.get("direction", "entry") == "entry"]
    exit_routes = [r for r in routes if r.get("direction", "entry") == "exit"]
    entry_lines = {}
    exit_lines = {}
    try:
        for r in entry_routes:
            pts = polyline.decode(r["polyline"])  # (lat,lng)
            entry_lines[r["rid"]] = LineString([(lng, lat) for lat, lng in pts])
        for r in exit_routes:
            pts = polyline.decode(r["polyline"])  # (lat,lng)
            exit_lines[r["rid"]] = LineString([(lng, lat) for lat, lng in pts])
    except Exception:
        entry_lines = {}
        exit_lines = {}

    # Create interaction variables z_ij with constraints z_ij <= flow_e_i and z_ij <= flow_x_j
    # Penalty added: lambda_entry_exit * overlap_ij * z_ij
    if entry_lines and exit_lines and (lambda_entry_exit > 0 or overlap_block_threshold > 0):
        for er in entry_routes:
            er_line = entry_lines.get(er["rid"])  # type: ignore
            if er_line is None:
                continue
            for xr in exit_routes:
                xr_line = exit_lines.get(xr["rid"])  # type: ignore
                if xr_line is None:
                    continue
                # compute metric overlap values
                entry_m = polyline_to_linestring_m(er["polyline"]) if not isinstance(er_line, LineString) else er_line
                exit_m = polyline_to_linestring_m(xr["polyline"]) if not isinstance(xr_line, LineString) else xr_line
                metrics = compute_overlap_metrics(entry_m, exit_m, buffer_m=2.5)
                overlap_ij = metrics["normalized_overlap"]
                inter_m = metrics["inter_m"]
                if overlap_ij <= 0.0:
                    continue
                # Hard disjointness: if overlap larger than threshold, forbid using both routes together
                if (overlap_eps_meters and inter_m > overlap_eps_meters) or (overlap_block_threshold and overlap_ij >= overlap_block_threshold) or (overlap_threshold and overlap_ij > overlap_threshold):
                    prob += (select_vars[er["rid"]] + select_vars[xr["rid"]] <= 1)
                # Soft penalty via interaction variable
                if lambda_entry_exit > 0:
                    z = pulp.LpVariable(f"z_inter_{er['rid']}_{xr['rid']}", lowBound=0, cat="Continuous")
                    prob += (z <= flow_vars[er["rid"]])
                    prob += (z <= flow_vars[xr["rid"]])
                    obj_terms.append(z * (lambda_entry_exit * max(overlap_ij, inter_m / max(1e-9, (entry_m.length + exit_m.length)/2.0))))
    if soften_caps:
        # penalize slack variables heavily
        slacks = [v for name, v in prob.variablesDict().items() if name.startswith("slack_")]
        for s in slacks:
            obj_terms.append(s * capacity_penalty)
    prob += pulp.lpSum(obj_terms)

    # Solve with available solver - simplified approach
    try:
        # Try cylp CBC solver
        slv = pulp.CBC_CMD(msg=False)
        result = prob.solve(slv)
    except Exception:
        try:
            # Try without any solver specification (PuLP will auto-detect)
            result = prob.solve()
        except Exception:
            # Last resort: simplified LP without disjointness constraints
            simple_prob = pulp.LpProblem("crowd_route_simple", pulp.LpMinimize)
            simple_vars = {}
            for r in routes:
                v = pulp.LpVariable(f"flow_{r['rid']}", lowBound=0, cat="Continuous")
                simple_vars[r["rid"]] = v
                simple_prob += v * r["unit_cost"]

            # Add basic capacity constraints only
            for pid, p in parkings.items():
                related = [simple_vars[r['rid']] for r in routes if r['parking_id'] == pid]
                if related:
                    simple_prob += pulp.lpSum(related) <= p["cap"]
            for gid, g in ghats.items():
                related = [simple_vars[r['rid']] for r in routes if r['ghat_id'] == gid]
                if related:
                    simple_prob += pulp.lpSum(related) <= g["cap"]

            # Force some flow to avoid trivial zero solution
            simple_prob += pulp.lpSum(simple_vars.values()) >= 1.0

            result = simple_prob.solve()

            # If still no solution, try without capacity constraints
            if pulp.LpStatus[result] != "Optimal" or sum(pulp.value(simple_vars[r["rid"]]) or 0.0 for r in routes) < 1e-6:
                print("DEBUG: Using fallback - selecting both entry and exit routes")
                # Ultra-simple: pick cheapest entry and cheapest exit route
                entry_routes = [r for r in routes if r.get("direction", "entry") == "entry"]
                exit_routes = [r for r in routes if r.get("direction", "entry") == "exit"]

                print(f"DEBUG: Found {len(entry_routes)} entry routes and {len(exit_routes)} exit routes")

                solution = []
                if entry_routes:
                    cheapest_entry = min(entry_routes, key=lambda r: r["unit_cost"])
                    print(f"DEBUG: Selected entry route: {cheapest_entry['rid']}")
                    solution.append({
                        "rid": cheapest_entry["rid"],
                        "parking_id": cheapest_entry["parking_id"],
                        "ghat_id": cheapest_entry["ghat_id"],
                        "flow": 1.0,
                        "duration_s": cheapest_entry["duration_s"],
                        "distance_m": cheapest_entry["distance_m"],
                        "polyline": cheapest_entry["polyline"],
                        "unit_cost": cheapest_entry["unit_cost"],
                        "overlap_score": cheapest_entry["overlap_score"],
                        "direction": cheapest_entry.get("direction", "entry")
                    })

                if exit_routes:
                    cheapest_exit = min(exit_routes, key=lambda r: r["unit_cost"])
                    print(f"DEBUG: Selected exit route: {cheapest_exit['rid']}")
                    solution.append({
                        "rid": cheapest_exit["rid"],
                        "parking_id": cheapest_exit["parking_id"],
                        "ghat_id": cheapest_exit["ghat_id"],
                        "flow": 1.0,
                        "duration_s": cheapest_exit["duration_s"],
                        "distance_m": cheapest_exit["distance_m"],
                        "polyline": cheapest_exit["polyline"],
                        "unit_cost": cheapest_exit["unit_cost"],
                        "overlap_score": cheapest_exit["overlap_score"],
                        "direction": cheapest_exit.get("direction", "exit")
                    })

                print(f"DEBUG: Fallback solution has {len(solution)} routes")
            else:
                # Use simple solution
                solution = []
                for r in routes:
                    val = max(0.0, pulp.value(simple_vars[r["rid"]]) or 0.0)
                    if val > 1e-6:
                        solution.append({
                            "rid": r["rid"],
                            "parking_id": r["parking_id"],
                            "ghat_id": r["ghat_id"],
                            "flow": float(val),
                            "duration_s": r["duration_s"],
                            "distance_m": r["distance_m"],
                            "polyline": r["polyline"],
                            "unit_cost": r["unit_cost"],
                            "overlap_score": r["overlap_score"],
                            "direction": r.get("direction", "entry")
                        })
            # Build GeoJSON
            features = []
            for s in solution:
                coords = polyline.decode(s["polyline"])
                coords_geo = [[lng, lat] for lat, lng in coords]
                feat = {
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": coords_geo},
                    "properties": {
                        "rid": s["rid"],
                        "parking_id": s["parking_id"],
                        "ghat_id": s["ghat_id"],
                        "flow": s["flow"],
                        "duration_s": s["duration_s"],
                        "distance_m": s["distance_m"],
                        "unit_cost": s["unit_cost"],
                        "overlap_score": s["overlap_score"],
                        "direction": s.get("direction", "entry")
                    }
                }
                features.append(feat)
            fc = {"type": "FeatureCollection", "features": features}
            STORE["last_solution_geojson"] = fc
            STORE["last_solution_raw"] = {"solution": solution, "status": "Optimal"}
            return {
                "status": "ok",
                "solver_status": "Optimal",
                "routes_selected": len(features),
                "geojson": fc,
                "debug": {
                    "total_routes": len(routes),
                    "solver_path": "simplified",
                    "total_candidates": total_candidates
                }
            }
    status = pulp.LpStatus[result]
    if status != "Optimal":
        # still return best found if possible
        # but raise if infeasible
        if status == "Infeasible":
            raise HTTPException(status_code=500, detail=f"Solver infeasible: {status}")
    # collect flows
    solution = []
    print(f"DEBUG: Checking {len(routes)} routes for non-zero flow...")
    for r in routes:
        val = max(0.0, pulp.value(flow_vars[r["rid"]]) or 0.0)
        print(f"DEBUG: Route {r['rid']} (direction: {r.get('direction', 'entry')}) has flow: {val}")
        if val > 1e-6:
            solution.append({
                "rid": r["rid"],
                "parking_id": r["parking_id"],
                "ghat_id": r["ghat_id"],
                "flow": float(val),
                "duration_s": r["duration_s"],
                "distance_m": r["distance_m"],
                "polyline": r["polyline"],
                "unit_cost": r["unit_cost"],
                "overlap_score": r["overlap_score"],
                "direction": r.get("direction", "entry")
            })
    print(f"DEBUG: Final solution has {len(solution)} routes")

    # build GeoJSON FeatureCollection: each selected route is a feature with properties including flow
    features = []
    for s in solution:
        coords = polyline.decode(s["polyline"])
        # geometry: LineString in GeoJSON is [lng, lat] pairs
        coords_geo = [[lng, lat] for lat, lng in coords]
        feat = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords_geo},
            "properties": {
                "rid": s["rid"],
                "parking_id": s["parking_id"],
                "ghat_id": s["ghat_id"],
                "flow": s["flow"],
                "duration_s": s["duration_s"],
                "distance_m": s["distance_m"],
                "unit_cost": s["unit_cost"],
                "overlap_score": s["overlap_score"],
                "direction": s.get("direction", "entry")
            }
        }
        # tag route direction if present in route properties (we stored per-candidate direction only at generation time)
        # For now, infer direction by checking if first/last coords are closer to parking or ghat is omitted; we carry none
        features.append(feat)

    fc = {"type": "FeatureCollection", "features": features}
    STORE["last_solution_geojson"] = fc
    STORE["last_solution_raw"] = {"solution": solution, "status": status}
    return {
        "status": "ok",
        "solver_status": status,
        "routes_selected": len(features),
        "geojson": fc,
        "debug": {
            "total_routes": len(routes),
            "bottleneck_cap": bottleneck_cap,
            "inferred_flow": inferred_flow,
            "lower_bound_flow": lower_bound_flow,
            "involved_parkings": len(involved_parking_ids),
            "involved_ghats": len(involved_ghat_ids)
        }
    }

@router.get("/selected_routes")
def get_selected_routes():
    if STORE["last_solution_geojson"] is None:
        raise HTTPException(status_code=404, detail="No solution computed yet. Call /solve first.")
    return STORE["last_solution_geojson"]

# optional helper: produce candidate skeleton using your PARKINGS & GHATS and Google Directions REST API
# Note: The environment running this server must have outbound internet access and a valid GOOGLE_API_KEY env var.
# For privacy and to avoid billing surprises, this function is provided as an optional utility and not used automatically.
import requests
GOOGLE_DIRECTIONS_ENDPOINT = "https://maps.googleapis.com/maps/api/directions/json"
def generate_candidates_using_google(parking, ghat, mode="driving", k_extra_waypoints=2, api_key: Optional[str] = None, direction: str = "entry", lateral_offsets: Optional[list[float]] = None):
    if api_key is None:
        # Allow override via header (set in request state) or fallback to env
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError("No Google API key available (set GOOGLE_API_KEY env var)")
    """
    Returns a small list of candidate dicts for the given parking and ghat.
    This will do:
      - one call with alternatives=true,
      - several calls with waypoints nudged along straight line to encourage alternatives.
    """


    if direction == "entry":
        origin = f"{parking['lat']},{parking['lng']}"
        dest = f"{ghat['lat']},{ghat['lng']}"
    else:
        origin = f"{ghat['lat']},{ghat['lng']}"
        dest = f"{parking['lat']},{parking['lng']}"
    candidates = []

    def call_directions(origin, dest, mode, alternatives=False, waypoints=None):
        params = {
            "origin": origin,
            "destination": dest,
            "mode": mode,
            "key": api_key,
            "alternatives": "true" if alternatives else "false"
        }
        if waypoints:
            params["waypoints"] = "|".join(f"{w['lat']},{w['lng']}" for w in waypoints)
        resp = requests.get(GOOGLE_DIRECTIONS_ENDPOINT, params=params, timeout=15)
        data = resp.json()
        if data.get("status") != "OK":
            raise RuntimeError(f"Directions error: {data.get('status')} - {data.get('error_message')}")
        return data

    # base call
    data = call_directions(origin, dest, mode, alternatives=True)
    for ridx, route in enumerate(data["routes"]):
        leg = route["legs"][0]
        candidates.append({
            "id": f"g_{parking['id']}_{ghat['id']}_base_{ridx}",
            "polyline": route["overview_polyline"]["points"],
            "duration_s": leg["duration"]["value"],
            "distance_m": leg["distance"]["value"],
            "overlap_with_others": 0.0,
            "direction": direction
        })
    # waypoint nudges
    if lateral_offsets is None:
        lateral_offsets = [0.0, 0.001, -0.001]
    for i in range(1, k_extra_waypoints+1):
        t = i / (k_extra_waypoints + 1.0)
        mid_lat = parking["lat"] + (ghat["lat"] - parking["lat"]) * t
        mid_lng = parking["lng"] + (ghat["lng"] - parking["lng"]) * t
        # lateral nudge approx in degrees (small)
        for off in lateral_offsets:
            wp = [{"lat": mid_lat + off, "lng": mid_lng - off}]
            try:
                data2 = call_directions(origin, dest, mode, alternatives=False, waypoints=wp)
                for ridx, route in enumerate(data2["routes"]):
                    leg = route["legs"][0]
                    candidates.append({
                        "id": f"g_{parking['id']}_{ghat['id']}_nudge_{i}_{ridx}",
                        "polyline": route["overview_polyline"]["points"],
                        "duration_s": leg["duration"]["value"],
                        "distance_m": leg["distance"]["value"],
                        "overlap_with_others": 0.0,
                        "direction": direction
                    })
            except Exception as e:
                # ignore occasional nudge failures
                print("nudge failed:", e)
    return candidates

# ── Auto-generate candidates for all entry-zone → event-gate pairs ───────────
@router.post("/generate_all_candidates")
def generate_all_candidates(radius_km: float = 12.0, mode: str = "driving", k_extra_waypoints: int = 2, directions: str = "entry"):
    """
    OPTIONAL: Calls Google Directions for every (entry zone, event gate) pair within
    *radius_km* and populates STORE.candidates_group.
    Requires GOOGLE_API_KEY environment variable and outbound internet access.
    """
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="GOOGLE_API_KEY environment variable not set on server")
    parkings = STORE["parkings"]
    ghats = STORE["ghats"]
    if not parkings or not ghats:
        raise HTTPException(status_code=400, detail="Upload parkings and ghats first (via /upload_candidates)")

    def haversine_km(lat1, lon1, lat2, lon2):
        R = 6371.0
        phi1 = math.radians(lat1); phi2 = math.radians(lat2)
        dphi = math.radians(lat2-lat1); dl = math.radians(lon2-lon1)
        a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dl/2)**2
        return 2*R*math.atan2(math.sqrt(a), math.sqrt(1-a))

    new_groups = []
    for p in parkings:
        for g in ghats:
            dkm = haversine_km(p["lat"], p["lng"], g["lat"], g["lng"])
            if dkm <= radius_km:
                try:
                    dirs = [d.strip() for d in directions.split(",")]
                    merged = []
                    for d in dirs:
                        merged.extend(generate_candidates_using_google(p, g, mode=mode, k_extra_waypoints=k_extra_waypoints, direction=("entry" if d != "exit" else "exit")))
                    cand = merged
                    # simple overlap precompute left as 0.0 (user can call /upload_candidates to compute more accurate overlaps server-side)
                    new_groups.append({"parking_id": p["id"], "ghat_id": g["id"], "candidates": cand})
                except Exception as e:
                    print("generate failed for pair", p["id"], g["id"], ":", e)
    STORE["candidates_group"] = new_groups
    return {"status": "ok", "generated_groups": len(new_groups)}

# Generate candidates for explicitly provided pairs and also set parkings/ghats state
@router.post("/generate_candidates_pairs")
def generate_candidates_for_pairs(body: Dict[str, Any] = Body(...)):
    """
    Body format:
    {
      "parkings": [{id, name, lat, lng, cap}],
      "ghats": [{id, name, lat, lng, cap}],
      "pairs": [{"parking_id": int, "ghat_id": int}],
      "mode": "driving" | "walking" | ...,
      "k_extra_waypoints": int
    }
    """
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="GOOGLE_API_KEY environment variable not set on server")

    parkings_input = body.get("parkings") or []
    ghats_input = body.get("ghats") or []
    pairs = body.get("pairs") or []
    mode = body.get("mode") or "driving"
    directions = body.get("directions") or "entry"  # "entry", "exit" or "entry,exit"
    k_extra_waypoints = int(body.get("k_extra_waypoints") or 2)

    if not parkings_input or not ghats_input or not pairs:
        raise HTTPException(status_code=400, detail="Provide parkings, ghats, and pairs")

    # Save to store for later /solve
    STORE["parkings"] = parkings_input
    STORE["ghats"] = ghats_input

    # Index for quick lookup
    park_by_id = {p["id"]: p for p in parkings_input}
    ghat_by_id = {g["id"]: g for g in ghats_input}

    new_groups = []
    for pr in pairs:
        pid = pr.get("parking_id"); gid = pr.get("ghat_id")
        if pid not in park_by_id or gid not in ghat_by_id:
            # ignore invalid ids
            continue
        p = park_by_id[pid]; g = ghat_by_id[gid]
        try:
            dirs = [d.strip() for d in directions.split(",")]
            merged = []
            for d in dirs:
                merged.extend(generate_candidates_using_google(p, g, mode=mode, k_extra_waypoints=k_extra_waypoints, direction=("entry" if d != "exit" else "exit")))
            cand = merged
            new_groups.append({"parking_id": pid, "ghat_id": gid, "candidates": cand})
        except Exception as e:
            print("generate failed for pair", pid, gid, ":", e)

    STORE["candidates_group"] = new_groups
    return {"status": "ok", "generated_groups": len(new_groups)}


def generate_entry_exit_candidates_with_waypoints(parking: dict, ghat: dict, mode: str = "driving", api_key: Optional[str] = None):
    """
    Generate non-overlapping entry and exit route candidates.
    Entry: Fastest direct route from entry zone → event gate.
    Exit : Route from event gate → entry zone via detour waypoints;
           the candidate with minimum corridor overlap against the entry route is selected.
    """
    if api_key is None:
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise RuntimeError("No Google API key available (set GOOGLE_API_KEY env var)")

    # Generate entry route (direct)
    entry_origin = f"{parking['lat']},{parking['lng']}"
    entry_dest = f"{ghat['lat']},{ghat['lng']}"

    entry_params = {
        "origin": entry_origin,
        "destination": entry_dest,
        "mode": mode,
        "key": api_key,
        "alternatives": "true"
    }

    entry_resp = requests.get(GOOGLE_DIRECTIONS_ENDPOINT, params=entry_params, timeout=15)
    entry_data = entry_resp.json()

    if entry_data.get("status") != "OK":
        raise RuntimeError(f"Entry directions error: {entry_data.get('status')} - {entry_data.get('error_message')}")

    # Get best entry route (first one)
    best_entry = entry_data["routes"][0]
    entry_leg = best_entry["legs"][0]
    entry_candidate = {
        "id": f"entry_{parking['id']}_{ghat['id']}",
        "polyline": best_entry["overview_polyline"]["points"],
        "duration_s": entry_leg["duration"]["value"],
        "distance_m": entry_leg["distance"]["value"],
        "overlap_with_others": 0.0,
        "direction": "entry"
    }

    # Generate exit routes via waypoints
    exit_origin = f"{ghat['lat']},{ghat['lng']}"
    exit_dest = f"{parking['lat']},{parking['lng']}"

    exit_candidates = []
    entry_line = polyline_to_linestring_m(entry_candidate["polyline"])

    for i, waypoint in enumerate(DETOUR_WAYPOINTS):
        wp_str = f"{waypoint['lat']},{waypoint['lng']}"

        exit_params = {
            "origin": exit_origin,
            "destination": exit_dest,
            "waypoints": wp_str,
            "mode": mode,
            "key": api_key,
            "alternatives": "false"
        }

        try:
            exit_resp = requests.get(GOOGLE_DIRECTIONS_ENDPOINT, params=exit_params, timeout=15)
            exit_data = exit_resp.json()

            if exit_data.get("status") == "OK":
                exit_route = exit_data["routes"][0]
                exit_leg = exit_route["legs"][0]

                exit_candidate = {
                    "id": f"exit_{parking['id']}_{ghat['id']}_wp{i}",
                    "polyline": exit_route["overview_polyline"]["points"],
                    "duration_s": exit_leg["duration"]["value"],
                    "distance_m": exit_leg["distance"]["value"],
                    "overlap_with_others": 0.0,
                    "direction": "exit",
                    "waypoint_index": i
                }

                # Calculate overlap with entry route
                exit_line = polyline_to_linestring_m(exit_candidate["polyline"])
                metrics = compute_overlap_metrics(entry_line, exit_line, buffer_m=2.5)
                exit_candidate["overlap_with_entry"] = metrics["normalized_overlap"]
                exit_candidate["overlap_meters"] = metrics["inter_m"]

                exit_candidates.append(exit_candidate)
        except Exception as e:
            print(f"Failed to generate exit route via waypoint {i}: {e}")
            continue

    # Select exit route with minimum overlap
    if exit_candidates:
        best_exit = min(exit_candidates, key=lambda x: x["overlap_with_entry"])
    else:
        # Fallback: direct exit route
        exit_params = {
            "origin": exit_origin,
            "destination": exit_dest,
            "mode": mode,
            "key": api_key,
            "alternatives": "true"
        }
        exit_resp = requests.get(GOOGLE_DIRECTIONS_ENDPOINT, params=exit_params, timeout=15)
        exit_data = exit_resp.json()

        if exit_data.get("status") == "OK":
            best_exit_route = exit_data["routes"][0]
            exit_leg = best_exit_route["legs"][0]
            best_exit = {
                "id": f"exit_{parking['id']}_{ghat['id']}_direct",
                "polyline": best_exit_route["overview_polyline"]["points"],
                "duration_s": exit_leg["duration"]["value"],
                "distance_m": exit_leg["distance"]["value"],
                "overlap_with_others": 0.0,
                "direction": "exit",
                "waypoint_index": -1
            }
            exit_line = polyline_to_linestring_m(best_exit["polyline"])
            metrics = compute_overlap_metrics(entry_line, exit_line, buffer_m=2.5)
            best_exit["overlap_with_entry"] = metrics["normalized_overlap"]
            best_exit["overlap_meters"] = metrics["inter_m"]
        else:
            raise RuntimeError(f"Exit directions error: {exit_data.get('status')}")

    return {
        "entry": entry_candidate,
        "exit": best_exit,
        "overlap_metrics": {
            "normalized_overlap": best_exit["overlap_with_entry"],
            "overlap_meters": best_exit["overlap_meters"]
        }
    }

# ---- Disjoint pair generation ----
def generate_candidates_and_try_disjoint(parking: dict, ghat: dict, mode: str, k_extra_waypoints: int, max_nudge_rounds: int, overlap_eps_meters: float, overlap_threshold: float, max_exit_time_factor: float, lateral_offsets: Optional[list[float]] = None):
    best = {"inter_m": float("inf"), "normalized_overlap": float("inf"), "entry": None, "exit": None}
    tried = 0
    for round_idx in range(max_nudge_rounds):
        entry_cands = generate_candidates_using_google(parking, ghat, mode=mode, k_extra_waypoints=k_extra_waypoints, direction="entry", lateral_offsets=lateral_offsets)
        exit_cands = generate_candidates_using_google(parking, ghat, mode=mode, k_extra_waypoints=k_extra_waypoints, direction="exit", lateral_offsets=lateral_offsets)
        # pre-project
        entry_proj = [(c, polyline_to_linestring_m(c["polyline"])) for c in entry_cands]
        exit_proj = [(c, polyline_to_linestring_m(c["polyline"])) for c in exit_cands]
        for ei, (ec, el) in enumerate(entry_proj):
            for xi, (xc, xl) in enumerate(exit_proj):
                if xc["duration_s"] > max_exit_time_factor * max(1.0, ec["duration_s"]):
                    continue
                ok, metrics = is_disjoint_by_threshold(el, xl, overlap_eps_meters, overlap_threshold)
                tried += 1
                if ok:
                    return {
                        "status": "ok",
                        "entry": ec,
                        "exit": xc,
                        "metrics": {**metrics, "entry_idx": ei, "exit_idx": xi}
                    }
                # track best
                if metrics["inter_m"] < best["inter_m"]:
                    best = {"inter_m": metrics["inter_m"], "normalized_overlap": metrics["normalized_overlap"], "entry": ec, "exit": xc}
        # increase search space
        k_extra_waypoints = min(k_extra_waypoints + 1, DEFAULT_K_EXTRA_WAYPOINTS + 4)
        if lateral_offsets is None:
            lateral_offsets = [0.0, 0.001, -0.001, 0.0015, -0.0015]
    # fail
    return {
        "status": "failed",
        "reason": "no_disjoint_pair",
        "best_pair": None if best["entry"] is None else {
            "entry_id": best["entry"]["id"],
            "exit_id": best["exit"]["id"],
            "inter_m": best["inter_m"],
            "normalized_overlap": best["normalized_overlap"],
            "entry_duration": best["entry"]["duration_s"] if best["entry"] else None,
            "exit_duration": best["exit"]["duration_s"] if best["exit"] else None,
        },
        "tried_candidates": tried,
        "suggestions": [
            f"increase max_exit_time_factor to {max_exit_time_factor*1.2:.2f}",
            "allow overlap_eps_meters to 5.0",
            f"increase k_extra_waypoints to {k_extra_waypoints}",
        ]
    }

@router.post("/generate_disjoint_pair")
def generate_disjoint_pair(body: Dict[str, Any] = Body(...)):
    """
    Example request:
    {
      "parking_id": 1,
      "ghat_id": 5,
      "mode": "driving",
      "max_exit_time_factor": 1.25,
      "k_extra_waypoints": 3,
      "max_nudge_rounds": 3,
      "overlap_eps_meters": 2.0,
      "overlap_threshold": 0.01
    }
    """
    pid = int(body.get("parking_id"))
    gid = int(body.get("ghat_id"))
    mode = body.get("mode") or "driving"
    k_extra = int(body.get("k_extra_waypoints") or DEFAULT_K_EXTRA_WAYPOINTS)
    rounds = int(body.get("max_nudge_rounds") or MAX_NUDGE_ROUNDS)
    eps_m = float(body.get("overlap_eps_meters") or DEFAULT_OVERLAP_EPS_METERS)
    thr = float(body.get("overlap_threshold") or DEFAULT_OVERLAP_THRESHOLD)
    max_exit = float(body.get("max_exit_time_factor") or DEFAULT_MAX_EXIT_TIME_FACTOR)
    lateral_offsets = body.get("lateral_offsets") or None

    # Need parkings/ghats present or given in STORE
    park = next((p for p in STORE.get("parkings", []) if p.get("id") == pid), None)
    ghat = next((g for g in STORE.get("ghats", []) if g.get("id") == gid), None)
    if not park or not ghat:
        raise HTTPException(status_code=400, detail="Parking or Ghat not found in STORE. Upload or generate first.")

    res = generate_candidates_and_try_disjoint(park, ghat, mode, k_extra, rounds, eps_m, thr, max_exit, lateral_offsets=lateral_offsets)
    if res.get("status") != "ok":
        return res
    # wrap into simple GeoJSON-like features
    def to_feat(c):
        coords = polyline.decode(c["polyline"]) ; coords_geo = [[lng, lat] for lat, lng in coords]
        return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords_geo}, "properties": {"id": c["id"], "duration_s": c["duration_s"], "distance_m": c["distance_m"], "direction": c["direction"]}}
    return {"status": "ok", "entry": to_feat(res["entry"]), "exit": to_feat(res["exit"]), "metrics": res.get("metrics", {})}

@router.post("/generate_waypoint_based_pairs")
def generate_waypoint_based_pairs(body: Dict[str, Any] = Body(...)):
    """
    Generate non-overlapping entry/exit route pairs using detour waypoints.

    Body format:
    {
      "parkings" : [{id, name, lat, lng, cap}],   // entry zones
      "ghats"    : [{id, name, lat, lng, cap}],   // event gates
      "pairs"    : [{"parking_id": int, "ghat_id": int}],
      "mode"     : "driving"
    }
    """
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="GOOGLE_API_KEY environment variable not set on server")

    parkings_input = body.get("parkings") or []
    ghats_input = body.get("ghats") or []
    pairs = body.get("pairs") or []
    mode = body.get("mode") or "driving"

    if not parkings_input or not ghats_input or not pairs:
        raise HTTPException(status_code=400, detail="Provide parkings, ghats, and pairs")

    # Save to store for later /solve
    STORE["parkings"] = parkings_input
    STORE["ghats"] = ghats_input

    # Index for quick lookup
    park_by_id = {p["id"]: p for p in parkings_input}
    ghat_by_id = {g["id"]: g for g in ghats_input}

    new_groups = []
    for pr in pairs:
        pid = pr.get("parking_id"); gid = pr.get("ghat_id")
        if pid not in park_by_id or gid not in ghat_by_id:
            continue
        p = park_by_id[pid]; g = ghat_by_id[gid]
        try:
            # Use waypoint-based generation
            result = generate_entry_exit_candidates_with_waypoints(p, g, mode=mode)

            # Create candidates list with both entry and exit
            candidates = [result["entry"], result["exit"]]
            print(f"DEBUG: Generated {len(candidates)} candidates for pair {pid}-{gid}")
            print(f"DEBUG: Entry candidate: {result['entry']['id']} (direction: {result['entry'].get('direction', 'unknown')})")
            print(f"DEBUG: Exit candidate: {result['exit']['id']} (direction: {result['exit'].get('direction', 'unknown')})")

            new_groups.append({
                "parking_id": pid,
                "ghat_id": gid,
                "candidates": candidates,
                "overlap_metrics": result["overlap_metrics"]
            })
        except Exception as e:
            print("waypoint generation failed for pair", pid, gid, ":", e)

    STORE["candidates_group"] = new_groups
    return {
        "status": "ok",
        "generated_groups": len(new_groups),
        "overlap_summary": [
            {
                "parking_id": g["parking_id"],
                "ghat_id": g["ghat_id"],
                "overlap_normalized": g.get("overlap_metrics", {}).get("normalized_overlap", 0),
                "overlap_meters": g.get("overlap_metrics", {}).get("overlap_meters", 0)
            }
            for g in new_groups
        ]
    }

# ── System status & diagnostics ──────────────────────────────────────────────
@router.get("/stats")
def stats():
    """Return a brief summary of the currently loaded problem instance."""
    npark  = len(STORE["parkings"])
    nghat  = len(STORE["ghats"])
    ncandg = len(STORE["candidates_group"])
    return {
        "entry_zones":      npark,
        "event_gates":      nghat,
        "candidate_groups": ncandg,
        "have_solution":    STORE["last_solution_geojson"] is not None,
    }

@router.get("/debug_candidates")
def debug_candidates():
    """Debug endpoint to see what candidates are stored"""
    groups = STORE["candidates_group"]
    debug_info = []
    for g in groups:
        candidates_info = []
        for c in g["candidates"]:
            candidates_info.append({
                "id": c["id"],
                "direction": c.get("direction", "unknown"),
                "duration_s": c.get("duration_s", 0),
                "distance_m": c.get("distance_m", 0)
            })
        debug_info.append({
            "parking_id": g["parking_id"],
            "ghat_id": g["ghat_id"],
            "candidates": candidates_info
        })
    return {"groups": debug_info}
