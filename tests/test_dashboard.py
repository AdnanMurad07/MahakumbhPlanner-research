"""Offline checks for the dashboard path described by the paper."""

import unittest
from unittest.mock import patch

import polyline
from shapely.geometry import LineString

from corridor_router import routing
from corridor_router.api import app, generate_combined_routes_endpoint
from corridor_router.geometry import compute_overlap_metrics
from corridor_router.sites import ENTRY_ZONES, EVENT_GATES


def provider_response(points, legs):
    return {"routes": [{
        "overview_polyline": {"points": polyline.encode(points)},
        "legs": [
            {"duration": {"value": seconds}, "distance": {"value": metres}}
            for seconds, metres in legs
        ],
    }]}


class TestDashboard(unittest.TestCase):
    def test_overlap_is_a_perimeter_index(self):
        line = LineString([(0, 0), (100, 0)])
        self.assertAlmostEqual(
            compute_overlap_metrics(line, LineString([(100, 0), (0, 0)]), 2.5)["normalized_overlap"],
            2.10,
        )
        self.assertAlmostEqual(
            compute_overlap_metrics(line, LineString([(0, 3), (100, 3)]), 2.5)["normalized_overlap"],
            2.04,
        )

    def test_combined_handler_selects_by_overlap_and_displays_first_leg(self):
        source, gate = ENTRY_ZONES[1], EVENT_GATES[0]
        source_point = (source["lat"], source["lng"])
        gate_point = (gate["lat"], gate["lng"])
        reference = provider_response([source_point, gate_point], [(420, 5000)])
        exit_route = provider_response([gate_point, source_point], [(900, 4000), (300, 2000)])
        less_overlap = provider_response(
            [source_point, (source_point[0], source_point[1] + 0.03), gate_point],
            [(1200, 6000), (300, 2500)],
        )

        def mock_provider(origin, destination, mode, key, alternatives=False, waypoints=None):
            if origin.startswith(str(gate["lat"])):
                return exit_route
            return less_overlap if waypoints else reference

        with patch.dict("os.environ", {"GOOGLE_API_KEY": "offline-placeholder"}):
            with patch.object(routing, "call_google_directions", side_effect=mock_provider) as calls:
                response = generate_combined_routes_endpoint({"parking_id": 2, "ghat_id": 1})
        features = {f["properties"]["direction"]: f["properties"] for f in response["geojson"]["features"]}
        self.assertEqual(calls.call_count, 12)
        self.assertEqual(sum(bool(call.kwargs.get("waypoints")) for call in calls.call_args_list), 10)
        self.assertEqual(features["entry"]["duration_s"], 1200)
        self.assertEqual(features["exit"]["duration_s"], 900)
        self.assertEqual(features["exit"]["distance_m"], 4000)
        self.assertLess(response["overlap_metrics"]["entry_exit_overlap"],
                        response["overlap_metrics"]["waypoint_overlap"])

    def test_api_routes(self):
        paths = app.openapi()["paths"]
        for endpoint in ("/health", "/generate_combined_routes", "/generate_disjoint_pair", "/solve"):
            self.assertIn(endpoint, paths)


if __name__ == "__main__":
    unittest.main()
