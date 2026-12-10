"""Ujjain entry zones, event gates and fixed return detour waypoints."""


DETOUR_WAYPOINTS = [
    {"lat": 23.182817127345785, "lng": 75.79385242375366},
    {"lat": 23.172924115330872, "lng": 75.77988438348576},
    {"lat": 23.166659369897257, "lng": 75.78914666795905},
    {"lat": 23.158851104233502, "lng": 75.78689943030794},
]


ENTRY_ZONES = [
    {"id": 1,  "name": "North Entry Zone — Zone A",  "lat": 23.18662280219278,  "lng": 75.75022205536028, "cap": 1200},
    {"id": 2,  "name": "North Entry Zone — Zone B",  "lat": 23.232057079346593, "lng": 75.76730851018873, "cap": 1200},
    {"id": 3,  "name": "Northeast Entry Zone — Zone C","lat": 23.22802724315323,  "lng": 75.79587755778202, "cap": 1200},
    {"id": 4,  "name": "Northeast Entry Zone — Zone D","lat": 23.224811746893266, "lng": 75.80087553553801, "cap": 1200},
    {"id": 5,  "name": "East Entry Zone — Zone E",   "lat": 23.19203815816575,  "lng": 75.8245316127179,  "cap": 1200},
    {"id": 6,  "name": "Southeast Entry Zone — Zone F","lat": 23.098619233442268, "lng": 75.87806165134069, "cap": 1200},
    {"id": 7,  "name": "Southeast Entry Zone — Zone G","lat": 23.123520506126106, "lng": 75.8404864611556,  "cap": 1200},
    {"id": 8,  "name": "South Entry Zone — Zone H",  "lat": 23.10653250781026,  "lng": 75.80640997383097, "cap": 1200},
    {"id": 9,  "name": "South Entry Zone — Zone I",  "lat": 23.11221426139876,  "lng": 75.80309493092503, "cap": 1200},
    {"id": 10, "name": "Southwest Entry Zone — Zone J","lat": 23.134119519345294, "lng": 75.7935105741665,  "cap": 1200},
    {"id": 11, "name": "Southwest Entry Zone — Zone K","lat": 23.127840766393867, "lng": 75.78948836875064, "cap": 1200},
]


EVENT_GATES = [
    {"id": 1, "name": "Main Venue — Gate 1", "lat": 23.186105503727106, "lng": 75.76397381852391, "cap": 2500},
    {"id": 2, "name": "Main Venue — Gate 2", "lat": 23.186278918131723, "lng": 75.76305292152048, "cap": 2500},
    {"id": 3, "name": "Main Venue — Gate 3", "lat": 23.184872410843035, "lng": 75.76268435429387, "cap": 2500},
    {"id": 4, "name": "Main Venue — Gate 4", "lat": 23.183281363088337, "lng": 75.76089186554412, "cap": 2500},
    {"id": 5, "name": "Arena Gate — Gate 5", "lat": 23.180564066697848, "lng": 75.75738911228694, "cap": 2500},
    {"id": 6, "name": "Arena Gate — Gate 6", "lat": 23.186918020530708, "lng": 75.76343255715332, "cap": 2500},
    {"id": 7, "name": "Arena Gate — Gate 7", "lat": 23.19013824612362,  "lng": 75.76373475950675, "cap": 2500},
]

# Aliases for backward compatibility (the API imports these names)
PARKINGS = ENTRY_ZONES
GHATS    = EVENT_GATES
