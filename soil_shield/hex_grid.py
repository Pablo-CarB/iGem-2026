from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import h3
from shapely import wkt as shapely_wkt
from shapely.geometry import Point, Polygon, shape as shapely_shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.strtree import STRtree

from config import H3_RESOLUTION, MAX_RADIUS_MILES
from soil_parser import SoilPolygon, parse_ssurgo_rows
from ssurgo_client import (
    fetch_polygon_geometries,
    fetch_polygons_in_bbox,
)


MILES_TO_METERS = 1609.344
EARTH_DEG_LAT_KM = 110.574


@dataclass
class GridResult:
    center_lon: float
    center_lat: float
    radius_mi: float
    cells: dict[str, Optional[SoilPolygon]]
    geometries: dict[str, BaseGeometry]
    cell_overlaps: dict[str, dict[str, float]] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.cell_overlaps is None:
            self.cell_overlaps = {}


def bbox_for_radius(
    lon: float, lat: float, radius_mi: float
) -> tuple[float, float, float, float]:
    """(min_lon, min_lat, max_lon, max_lat) covering radius_mi around the point."""
    radius_km = radius_mi * MILES_TO_METERS / 1000.0
    dlat = radius_km / EARTH_DEG_LAT_KM
    dlon = radius_km / (EARTH_DEG_LAT_KM * max(math.cos(math.radians(lat)), 1e-9))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def _k_for_radius(radius_mi: float, resolution: int) -> int:
    """how many h3 rings around the center to safely cover the radius circle."""
    radius_m = radius_mi * MILES_TO_METERS
    edge_m = h3.average_hexagon_edge_length(resolution, unit="m")
    return max(1, math.ceil(radius_m / edge_m) + 2)


def _cells_within_radius(
    lon: float, lat: float, radius_mi: float, resolution: int
) -> list[str]:
    """h3 cells whose centers fall within radius_mi of (lon, lat)."""
    center = h3.latlng_to_cell(lat, lon, resolution)
    k = _k_for_radius(radius_mi, resolution)
    candidates = h3.grid_disk(center, k)
    out = []
    for c in candidates:
        clat, clon = h3.cell_to_latlng(c)
        if _haversine_miles(lon, lat, clon, clat) <= radius_mi:
            out.append(c)
    return out


def _haversine_miles(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """great-circle distance in miles."""
    R_km = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return (R_km * c) / 1.609344


def _load_geometries(mukeys: list[str]) -> dict[str, BaseGeometry]:
    """fetch wkts from ssurgo and union them per-mukey into one shapely geom."""
    raw = fetch_polygon_geometries(mukeys)
    out: dict[str, BaseGeometry] = {}
    for mk, wkts in raw.items():
        geoms = []
        for w in wkts:
            try:
                g = shapely_wkt.loads(w)
            except Exception:
                continue
            if g and not g.is_empty:
                geoms.append(g)
        if not geoms:
            continue
        if len(geoms) == 1:
            out[mk] = geoms[0]
        else:
            out[mk] = unary_union(geoms)
    return out


def _hex_polygon(cell: str) -> Polygon:
    return shapely_shape(hex_to_geojson(cell))


NO_DATA_HEX_FRACTION: float = 0.5


def build_grid(
    center_lon: float,
    center_lat: float,
    radius_miles: float,
    depth_top: float = 0.0,
    depth_bot: float = 5.0,
) -> GridResult:
    """build an h3 res-10 grid covering radius_miles around (lon, lat).

    horizons are restricted to those overlapping (depth_top, depth_bot) cm
    when ssurgo is queried.

    each cell is assigned a SoilPolygon by area-weighted overlap:

    - if no-data polygons (water, urban, rock, pits) cover more than
      NO_DATA_HEX_FRACTION of the hex, the hex is assigned to the largest
      such no-data polygon. this catches hexes that straddle a shore where
      a water mapunit covers most of it.
    - otherwise the hex is assigned to whichever has-data polygon overlaps
      the most, falling back to the largest overlap of any kind.

    cells with no ssurgo overlap at all are stored as None.
    """
    if radius_miles <= 0:
        raise ValueError("radius_miles must be > 0")
    if radius_miles > MAX_RADIUS_MILES:
        raise ValueError(
            f"radius_miles={radius_miles} exceeds MAX_RADIUS_MILES={MAX_RADIUS_MILES}"
        )
    if depth_top < 0 or depth_bot <= depth_top:
        raise ValueError(
            f"invalid depth band ({depth_top}, {depth_bot}); need 0 <= top < bot"
        )

    min_lon, min_lat, max_lon, max_lat = bbox_for_radius(
        center_lon, center_lat, radius_miles
    )
    rows = fetch_polygons_in_bbox(min_lon, min_lat, max_lon, max_lat,
                                    depth_top=depth_top, depth_bot=depth_bot)
    polys: dict[str, SoilPolygon] = parse_ssurgo_rows(rows)
    geometries = _load_geometries(list(polys.keys()))

    cells = _cells_within_radius(
        center_lon, center_lat, radius_miles, H3_RESOLUTION
    )

    hex_polys: dict[str, Polygon] = {c: _hex_polygon(c) for c in cells}
    if hex_polys:
        try:
            envelope: Optional[BaseGeometry] = unary_union(list(hex_polys.values()))
        except Exception:
            envelope = None
    else:
        envelope = None

    clipped: dict[str, BaseGeometry] = {}
    if envelope is not None:
        for mk, g in geometries.items():
            try:
                ix = g.intersection(envelope)
            except Exception:
                continue
            if not ix.is_empty:
                clipped[mk] = ix

    geom_list = list(clipped.values())
    mukey_by_idx = list(clipped.keys())
    tree = STRtree(geom_list) if geom_list else None

    grid: dict[str, Optional[SoilPolygon]] = {}
    cell_overlaps: dict[str, dict[str, float]] = {}
    for cell, hex_poly in hex_polys.items():
        hex_area = hex_poly.area
        if hex_area <= 0 or tree is None:
            grid[cell] = None
            cell_overlaps[cell] = {}
            continue

        overlap: dict[str, float] = {}
        for idx in tree.query(hex_poly):
            mk = mukey_by_idx[int(idx)]
            try:
                ix = hex_poly.intersection(clipped[mk])
            except Exception:
                continue
            if ix.is_empty:
                continue
            overlap[mk] = ix.area / hex_area

        cell_overlaps[cell] = overlap

        if not overlap:
            grid[cell] = None
            continue

        no_data_overlap = {mk: f for mk, f in overlap.items()
                            if (p := polys.get(mk)) is not None and not p.has_data}
        no_data_frac = sum(no_data_overlap.values())

        if no_data_frac > NO_DATA_HEX_FRACTION and no_data_overlap:
            chosen = max(no_data_overlap, key=no_data_overlap.get)
        else:
            land_overlap = {mk: f for mk, f in overlap.items()
                             if (p := polys.get(mk)) is not None and p.has_data}
            if land_overlap:
                chosen = max(land_overlap, key=land_overlap.get)
            else:
                chosen = max(overlap, key=overlap.get)

        grid[cell] = polys.get(chosen)

    return GridResult(
        center_lon=center_lon,
        center_lat=center_lat,
        radius_mi=radius_miles,
        cells=grid,
        geometries=clipped,
        cell_overlaps=cell_overlaps,
    )


def hex_to_geojson(h3_index: str) -> dict:
    """geojson polygon (lng, lat order) for an h3 cell."""
    boundary = h3.cell_to_boundary(h3_index)
    coords = [[lng, lat] for (lat, lng) in boundary]
    coords.append(coords[0])
    return {"type": "Polygon", "coordinates": [coords]}
