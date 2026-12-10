# Algorithm and reproducibility notes

## Dashboard call path

1. [The frontend](../frontend/app.js) sends the entry zone ID, event gate ID and `driving` mode to [the combined endpoint](../corridor_router/api.py).
2. [The routing module](../corridor_router/routing.py) asks the provider for inbound alternatives and uses the first returned route as the reference.
3. It requests one inbound-to-outbound comparison for each of four fixed return detours. Each request runs from the event gate to the entry zone via one stopover. It keeps the eligible response with the lowest overlap. If every detour request fails, it uses the first direct return result.
4. With the exit fixed, it requests inbound alternatives again and adds up to six waypoint requests. The waypoint queries use two anchor points at one-third and two-thirds of the straight latitude–longitude interval. Each anchor has offsets of 0, +0.001° and −0.001° applied to latitude and subtracted from longitude.
5. It picks the inbound candidate with the lowest overlap against the chosen exit. The response contains both GeoJSON features and the index for the final pair. Ties retain the first encountered candidate. With successful initial and inbound alternatives calls, the normal sequence attempts 12 provider requests. If all four detours fail, the fallback adds one request.

The search is sequential and depends on the returned alternatives. The dashboard adds a 5% display badge without filtering routes. The separate threshold and flow endpoints in [experimental.py](../corridor_router/experimental.py) do not run during a combined-route request.

## Geometry and response fields

[Geometry code](../corridor_router/geometry.py) decodes the overview polyline, transforms WGS84 coordinates (EPSG:4326) to Web Mercator (EPSG:3857) and buffers each line by 2.5 projected metres with flat ends. It divides the Shapely length of the intersection of the buffers by the average of the two unbuffered lines' lengths, with a floor of 10⁻⁹ for the denominator. For a polygon intersection, Shapely length is perimeter. For example, a straight 100 m line compared with its reverse has a perimeter of 210 m and an index of 2.10.

The top-level `overlap_metrics.entry_exit_overlap` holds the final pair's index. `waypoint_overlap` describes the chosen outbound candidate against the initial inbound reference. In the route features, `duration_s` and `distance_m` are the first leg's provider values, while the displayed geometry uses the full overview polyline. Stopover waypoints can produce multiple legs. See [the provider's waypoint documentation](https://developers.google.com/maps/documentation/directions/get-directions#influence_routes_with_stopover_and_pass-through_waypoints).

## Try the API

With the server running and your key configured, send a request using the interactive API documentation or a client. These are example configuration IDs. The archive does not establish the IDs used for the figure in the paper.

```http
POST /generate_combined_routes
Content-Type: application/json

{"parking_id": 2, "ghat_id": 1, "mode": "driving"}
```

The tests cover a known overlap geometry, the choice of an inbound alternative independently of duration, the first-leg behaviour, and the dashboard and experimental endpoint registration. To evaluate an independent fastest-outbound baseline, query the return direction without a forced stop, select by summed leg duration, and score that geometry against the fixed final entry route under the same buffer settings. A timed evaluation should log provider retrieval, geometry processing and selection separately. The archive contains one illustrated pair. Synthetic tests and fresh provider queries provide separate evidence.
