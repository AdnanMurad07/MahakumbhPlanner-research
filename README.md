# Event Corridor Router

Research code for *Disjoint Corridor Routing for Large-Scale Event Mobility Using Network Optimization* by Adnan Murad and Namrata Tapaswi. The prototype uses driving directions to screen inbound and outbound route pairs in Ujjain, India. A FastAPI backend returns route geometries and overlap indices to a Leaflet dashboard.

## Review the code

| File | Responsibility |
| --- | --- |
| [corridor_router/routing.py](corridor_router/routing.py) | Generate candidates and select the two corridors in sequence |
| [corridor_router/geometry.py](corridor_router/geometry.py) | Decode polylines, project coordinates and score geometric overlap |
| [corridor_router/directions.py](corridor_router/directions.py) | Send requests to Google Directions API (Legacy) |
| [corridor_router/sites.py](corridor_router/sites.py) | Define the Ujjain entry zones, event gates and detour waypoints |
| [corridor_router/api.py](corridor_router/api.py) | Serve the dashboard and its combined-route API |
| [corridor_router/experimental.py](corridor_router/experimental.py) | Expose the separate threshold-based and PuLP flow experiments |
| [frontend/](frontend/) | Draw the selected routes, map markers and summary values |
| [tests/](tests/) | Verify the published method offline with synthetic routes and mocked provider responses |

See [Algorithm and reproducibility notes](docs/method.md) for the call sequence, scoring formula, API request and limits of comparison with the archived Ujjain screenshots.

## Set up locally

Use Python 3.12. Create a virtual environment and install the pinned direct dependencies.

```sh
python -m venv .venv
# Activate on macOS or Linux:
source .venv/bin/activate
# Activate in Windows PowerShell:
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Run the offline checks. These use neither an API key nor a live provider.

```sh
python -m unittest discover -s tests -v
```

For live directions, copy `.env.example` to `.env` and enter your own server-side `GOOGLE_API_KEY` for a project with [Directions API (Legacy)](https://developers.google.com/maps/documentation/directions/get-directions) enabled. Keep the key outside version control. Provider requests can incur charges.

```sh
python -m uvicorn corridor_router.api:app
```

Open [the local dashboard](http://localhost:8000/) or [the API documentation](http://localhost:8000/docs). Select an entry zone and event gate, then generate the two corridors. The dashboard uses Leaflet with a CARTO basemap and OpenStreetMap attribution. The legacy Uvicorn command `python -m uvicorn mahakumbh_planner_api:app` also works.

## Interpret the output

The overlap index divides the perimeter of the intersecting route buffers by mean route centreline length. It can exceed 1, even though the dashboard uses percentage formatting. When a route includes a stopover, the current code displays the first leg's duration and distance. Use all returned legs for full-journey comparisons. The offline checks reproduce both behaviours with synthetic inputs. The archived provider responses for the paper's Ujjain pair are unavailable.
