"""Compatibility imports for earlier Python clients."""

from corridor_router.directions import GOOGLE_DIRECTIONS_ENDPOINT, call_google_directions
from corridor_router.geometry import (
    compute_overlap_metrics,
    is_disjoint_by_threshold,
    polyline_to_linestring_m,
)
from corridor_router.routing import (
    find_optimal_entry_route,
    generate_candidates_using_google,
    generate_combined_routes,
    generate_entry_exit_candidates_with_waypoints,
)
from corridor_router.sites import DETOUR_WAYPOINTS, ENTRY_ZONES, EVENT_GATES, GHATS, PARKINGS

__all__ = [
    "DETOUR_WAYPOINTS", "ENTRY_ZONES", "EVENT_GATES", "GHATS", "PARKINGS",
    "GOOGLE_DIRECTIONS_ENDPOINT", "call_google_directions", "compute_overlap_metrics",
    "is_disjoint_by_threshold", "polyline_to_linestring_m", "find_optimal_entry_route",
    "generate_candidates_using_google", "generate_combined_routes",
    "generate_entry_exit_candidates_with_waypoints",
]
