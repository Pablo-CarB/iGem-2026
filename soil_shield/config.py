from __future__ import annotations

SSURGO_ENDPOINT: str = "https://sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest"

MAX_RADIUS_MILES: float = 2.0

SURFACE_DEPTH_TOP_CM: int = 0
SURFACE_DEPTH_BOTTOM_CM: int = 5

H3_RESOLUTION: int = 10

NO_DATA_COMPONENTS: frozenset[str] = frozenset({
    "urban land",
    "udorthents",
    "water",
    "rock outcrop",
    "beaches",
    "pits",
    "dumps",
    "made land",
    "gravel pit",
    "quarry",
})

NO_DATA_THRESHOLD_PCT: float = 80.0
