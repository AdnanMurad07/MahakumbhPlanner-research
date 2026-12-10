"""Project route polylines and compute the prototype's overlap index."""

import polyline
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.ops import transform


_WGS84_TO_WEBMERC = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)


def polyline_to_linestring_m(poly_str: str) -> LineString:
    """Decode encoded polyline (lat,lon) → LineString in meters (EPSG:3857).
    Buffer distances and lengths are expressed in projected units.
    """
    pts = polyline.decode(poly_str)          # list[(lat,lon)]
    line_deg = LineString([(lng, lat) for lat, lng in pts])
    line_m = transform(lambda x, y, z=None: _WGS84_TO_WEBMERC.transform(x, y), line_deg)
    return line_m


def compute_overlap_metrics(lineA_m: LineString, lineB_m: LineString, buffer_m: float) -> dict:
    """Return the buffered-intersection length and the prototype's overlap index.

    A polygon's length is its perimeter. The resulting index can exceed 1.
    Keep the existing field names for clients of the prototype.
    """
    bufA  = lineA_m.buffer(buffer_m, cap_style=2)
    bufB  = lineB_m.buffer(buffer_m, cap_style=2)
    inter = bufA.intersection(bufB)
    try:
        inter_len = float(inter.length)
    except Exception:
        inter_len = 0.0
    denom = max(1e-9, (lineA_m.length + lineB_m.length) / 2.0)
    return {"inter_m": inter_len, "normalized_overlap": inter_len / denom}


def is_disjoint_by_threshold(
    lineA_m: LineString,
    lineB_m: LineString,
    overlap_eps_meters: float,
    overlap_threshold: float,
    buffer_m: float = 2.5,
) -> tuple[bool, dict]:
    """Check if two routes are disjoint based on overlap thresholds."""
    metrics = compute_overlap_metrics(lineA_m, lineB_m, buffer_m)
    ok = (metrics["inter_m"] <= overlap_eps_meters) or (
        metrics["normalized_overlap"] <= overlap_threshold
    )
    return ok, metrics
