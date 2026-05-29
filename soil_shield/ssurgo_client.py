from __future__ import annotations

from typing import Optional

import requests

from config import SSURGO_ENDPOINT


class SsurgoTooLarge(requests.HTTPError):
    """sda returned 413; the request or response was too big for the server."""


def _post_sql(sql: str, timeout: int = 30) -> list[dict]:
    """post some sql to sda and return rows as dicts."""
    payload = {"query": sql, "format": "JSON+COLUMNNAME"}
    r = requests.post(SSURGO_ENDPOINT, json=payload, timeout=timeout)
    if r.status_code == 413:
        raise SsurgoTooLarge("413 too large", response=r)
    r.raise_for_status()
    data = r.json()
    table = data.get("Table") or []
    if not table:
        return []
    columns = [str(c) for c in table[0]]
    return [dict(zip(columns, row)) for row in table[1:]]


_SQL_TEMPLATE = """
SELECT
    mu.mukey,
    mu.muname,
    la.areasymbol,
    la.areaname,
    mu.muacres,
    c.cokey,
    c.compname,
    c.comppct_r,
    c.majcompflag,
    c.drainagecl,
    c.taxorder,
    c.taxsuborder,
    h.hzname,
    h.hzdept_r,
    h.hzdepb_r,
    h.om_r,
    h.ph1to1h2o_r,
    h.sandtotal_r,
    h.claytotal_r
FROM mapunit AS mu
INNER JOIN legend AS la ON la.lkey = mu.lkey
LEFT OUTER JOIN component AS c ON c.mukey = mu.mukey
LEFT OUTER JOIN chorizon  AS h ON h.cokey = c.cokey
                              AND h.hzdept_r < 5 AND h.hzdepb_r > 0
WHERE mu.mukey IN ({mukey_list})
ORDER BY mu.mukey, c.comppct_r DESC, h.hzdept_r ASC
""".strip()


_MUKEY_BBOX_SQL = (
    "SELECT DISTINCT mukey FROM "
    "SDA_Get_Mukey_from_intersection_with_WktWgs84("
    "'POLYGON(({minlon} {minlat}, {maxlon} {minlat}, "
    "{maxlon} {maxlat}, {minlon} {maxlat}, {minlon} {minlat}))'"
    ")"
)


_MUKEY_POINT_SQL = """
SELECT DISTINCT mukey
FROM SDA_Get_Mukey_from_intersection_with_WktWgs84(
    'POINT({lon} {lat})'
)
""".strip()


_GEOMETRY_SQL = """
SELECT mupolygongeo.STAsText() AS wkt
FROM mupolygon
WHERE mukey = {mukey}
""".strip()


_GEOMETRY_BULK_SQL = """
SELECT mukey, mupolygongeo.STAsText() AS wkt
FROM mupolygon
WHERE mukey IN ({mukey_list})
""".strip()


_JOIN_CHUNK_SIZE: int = 200
_GEOMETRY_CHUNK_SIZE: int = 50
_MIN_CHUNK_SIZE: int = 1


def _chunked(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _post_chunked(items: list[str], chunk_size: int, build_sql, timeout: int) -> list[dict]:
    """run build_sql(chunk) for each chunk; halve the chunk and retry on 413."""
    out: list[dict] = []
    queue: list[list[str]] = list(_chunked(items, chunk_size))
    while queue:
        chunk = queue.pop(0)
        sql = build_sql(chunk)
        try:
            out.extend(_post_sql(sql, timeout=timeout))
        except SsurgoTooLarge:
            if len(chunk) <= _MIN_CHUNK_SIZE:
                raise
            mid = max(1, len(chunk) // 2)
            queue.insert(0, chunk[mid:])
            queue.insert(0, chunk[:mid])
    return out


def _fetch_by_mukeys(mukeys: list[str], timeout: int) -> list[dict]:
    if not mukeys:
        return []
    return _post_chunked(
        mukeys, _JOIN_CHUNK_SIZE,
        lambda chunk: _SQL_TEMPLATE.format(
            mukey_list=",".join(str(m) for m in chunk)),
        timeout,
    )


def fetch_polygons_in_bbox(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    timeout: int = 30,
) -> list[dict]:
    """raw rows for every mapunit touching the bbox."""
    sql = _MUKEY_BBOX_SQL.format(
        minlon=min_lon, minlat=min_lat,
        maxlon=max_lon, maxlat=max_lat,
    )
    mukey_rows = _post_sql(sql, timeout=timeout)
    mukeys = [r["mukey"] for r in mukey_rows if r.get("mukey")]
    return _fetch_by_mukeys(mukeys, timeout=timeout)


def fetch_polygons_at_point(
    lon: float,
    lat: float,
    timeout: int = 30,
) -> list[dict]:
    """raw rows for the polygon containing this point."""
    sql = _MUKEY_POINT_SQL.format(lon=lon, lat=lat)
    mukey_rows = _post_sql(sql, timeout=timeout)
    mukeys = [r["mukey"] for r in mukey_rows if r.get("mukey")]
    return _fetch_by_mukeys(mukeys, timeout=timeout)


def fetch_polygon_geometry(mukey: str, timeout: int = 30) -> Optional[str]:
    """wkt polygon for a mukey, or none if not found.

    a single mukey can have many disjoint polygon rows; this returns the
    first one. use fetch_polygon_geometries() for spatial joins.
    """
    sql = _GEOMETRY_SQL.format(mukey=mukey)
    rows = _post_sql(sql, timeout=timeout)
    if not rows:
        return None
    return rows[0].get("wkt")


def fetch_polygon_geometries(
    mukeys: list[str],
    timeout: int = 60,
) -> dict[str, list[str]]:
    """{mukey: [wkt, ...]} for the given mukeys.

    each mukey can map to many disjoint polygons. chunked with auto-bisect
    on 413 because wkt responses can be tens of mb.
    """
    if not mukeys:
        return {}
    rows = _post_chunked(
        mukeys, _GEOMETRY_CHUNK_SIZE,
        lambda chunk: _GEOMETRY_BULK_SQL.format(
            mukey_list=",".join(str(m) for m in chunk)),
        timeout,
    )
    out: dict[str, list[str]] = {}
    for r in rows:
        mk = str(r.get("mukey"))
        wkt = r.get("wkt")
        if wkt:
            out.setdefault(mk, []).append(wkt)
    return out
