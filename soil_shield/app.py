from __future__ import annotations

from dataclasses import asdict
from typing import Any, Optional

import dash
import dash_leaflet as dl
import h3
from dash import Input, Output, State, dcc, html, no_update
from shapely.geometry import mapping as shapely_mapping
from shapely.geometry.base import BaseGeometry

from config import MAX_RADIUS_MILES
from hex_grid import build_grid, hex_to_geojson
from soil_parser import SoilPolygon

DATA_COLOR = "#88c070"
DATA_STROKE = "#3d6b2e"
WATER_COLOR = "#4a90b8"
NODATA_COLOR = "#9aa0a6"
OUTLINE_COLOR = "#222222"
SELECTED_STROKE = "#ff6b35"

DEFAULT_ZOOM = 14


def _polygon_payload(p: SoilPolygon) -> dict:
    """component and horizon detail for the side panel, json-safe."""
    return {
        "mukey": p.mukey,
        "muname": p.map_unit_name,
        "survey_area": p.survey_area,
        "area_symbol": p.area_symbol,
        "total_acres": p.total_acres,
        "has_data": p.has_data,
        "components": [
            {
                "name": c.name,
                "pct": c.pct,
                "is_major": c.is_major,
                "drainage_class": c.drainage_class,
                "taxonomic_order": c.taxonomic_order,
                "taxonomic_suborder": c.taxonomic_suborder,
                "horizons": [asdict(h) for h in c.horizons],
            }
            for c in p.components
        ],
    }


def _polygons_to_geojson(
    geometries: dict[str, BaseGeometry],
    polys: dict[str, SoilPolygon],
) -> dict:
    """featurecollection of ssurgo polygon outlines.

    geometries are already clipped to the hex coverage area by build_grid.
    """
    features = []
    for mukey, geom in geometries.items():
        if geom.is_empty:
            continue
        try:
            geo = shapely_mapping(geom)
        except Exception:
            continue
        p = polys.get(mukey)
        features.append({
            "type": "Feature",
            "geometry": geo,
            "properties": {
                "mukey": mukey,
                "muname": p.map_unit_name if p else None,
                "has_data": bool(p.has_data) if p else False,
            },
        })
    return {"type": "FeatureCollection", "features": features}


def _is_water_polygon(p: Optional[SoilPolygon]) -> bool:
    """true if the polygon's name or top component reads as water."""
    if p is None:
        return False
    name = (p.map_unit_name or "").lower()
    if "water" in name:
        return True
    if p.components:
        top = (p.components[0].name or "").lower()
        if "water" in top:
            return True
    return False


def _grid_to_geojson(
    grid: dict[str, Optional[SoilPolygon]],
    overlaps: dict[str, dict[str, float]],
    polys: dict[str, SoilPolygon],
    category: str,
) -> dict:
    """featurecollection of hexes for one category.

    category is 'data', 'water', or 'nodata'. nodata covers urban, rock
    outcrop, pits, null-property polygons, and hexes with no overlap.

    each feature carries an `overlap` property: every polygon intersecting
    the hex (sorted by fraction desc), so the side panel can list
    "X% [muname]" per hex.
    """
    features = []
    for h3_id, poly in grid.items():
        is_water = _is_water_polygon(poly)
        if category == "data":
            include = poly is not None and poly.has_data
        elif category == "water":
            include = poly is not None and not poly.has_data and is_water
        else:
            include = poly is None or (not poly.has_data and not is_water)
        if not include:
            continue
        overlap_list = sorted(
            (
                {
                    "mukey": mk,
                    "muname": (polys.get(mk).map_unit_name
                                if polys.get(mk) else None),
                    "fraction": frac,
                    "has_data": bool(polys.get(mk).has_data)
                                 if polys.get(mk) else False,
                }
                for mk, frac in (overlaps.get(h3_id) or {}).items()
            ),
            key=lambda d: -d["fraction"],
        )
        features.append({
            "type": "Feature",
            "geometry": hex_to_geojson(h3_id),
            "properties": {
                "h3": h3_id,
                "mukey": poly.mukey if poly else None,
                "muname": poly.map_unit_name if poly else None,
                "has_data": bool(poly.has_data) if poly else False,
                "category": category,
                "overlap": overlap_list,
            },
        })
    return {"type": "FeatureCollection", "features": features}


def _zoom_for_radius(radius_mi: float) -> int:
    if radius_mi <= 0.4:
        return 15
    if radius_mi <= 0.8:
        return 14
    if radius_mi <= 1.5:
        return 13
    return 12


app = dash.Dash(__name__, title="SOIL Shield v1", update_title=None)
server = app.server

_form = html.Div(
    [
        html.H2("SOIL Shield", style={"margin": "0 0 4px 0"}),
        html.Div("",
                 style={"color": "#666", "marginBottom": "16px",
                        "fontSize": "13px"}),
        html.Label("Latitude (°N)"),
        dcc.Input(id="lat-input", type="number", placeholder="e.g. 42.3197",
                  step=0.0001, value=42.3197, style={"width": "100%"}),
        html.Label("Longitude (°E, negative for W)", style={"marginTop": "8px"}),
        dcc.Input(id="lon-input", type="number", placeholder="e.g. -71.1192",
                  step=0.0001, value=-71.1192, style={"width": "100%"}),
        html.Label(f"Radius in miles (0.1 – {MAX_RADIUS_MILES})",
                   style={"marginTop": "8px"}),
        dcc.Input(id="radius-input", type="number", step=0.1, value=1.0,
                   style={"width": "100%"}),
        dcc.Checklist(
            id="show-outlines",
            options=[{"label": " Show SSURGO polygon outlines",
                       "value": "on"}],
            value=["on"],
            style={"marginTop": "10px", "fontSize": "13px"},
        ),
        html.Button("Run analysis", id="run-button", n_clicks=0,
                    style={"marginTop": "12px", "width": "100%",
                           "padding": "8px", "background": "#4a90b8",
                           "color": "#fff", "border": "none",
                           "borderRadius": "4px", "cursor": "pointer"}),
        dcc.Loading(html.Div(id="status-msg",
                             style={"marginTop": "8px", "fontSize": "13px",
                                    "color": "#444"})),
        html.Hr(),
        html.Div(
            [
                html.Div("US lat/lon only",
                         style={"fontSize": "12px", "color": "#888"}),
                html.Div("Radius capped at 2.0 mi",
                         style={"fontSize": "12px", "color": "#888"}),
            ],
        ),
    ],
    style={"padding": "16px", "background": "#fafafa",
           "borderRight": "1px solid #ddd", "overflowY": "auto",
           "width": "280px", "boxSizing": "border-box"},
)

_EMPTY_FC = {"type": "FeatureCollection", "features": []}

_map = html.Div(
    dl.Map(
        id="leaflet-map",
        children=[
            dl.TileLayer(
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                attribution=("&copy; <a href='https://www.openstreetmap.org/"
                             "copyright'>OpenStreetMap</a>"),
            ),
            dl.GeoJSON(
                id="hex-nodata",
                data=_EMPTY_FC,
                options={"style": {"color": NODATA_COLOR, "weight": 0.5,
                                    "fillColor": NODATA_COLOR,
                                    "fillOpacity": 0.4}},
            ),
            dl.GeoJSON(
                id="hex-water",
                data=_EMPTY_FC,
                options={"style": {"color": WATER_COLOR, "weight": 0.5,
                                    "fillColor": WATER_COLOR,
                                    "fillOpacity": 0.5}},
            ),
            dl.GeoJSON(
                id="hex-data",
                data=_EMPTY_FC,
                options={"style": {"color": DATA_STROKE, "weight": 1.0,
                                    "fillColor": DATA_COLOR,
                                    "fillOpacity": 0.5,
                                    "opacity": 0.9}},
            ),
            dl.GeoJSON(
                id="poly-outline-layer",
                data=_EMPTY_FC,
                options={"style": {"color": OUTLINE_COLOR, "weight": 1.0,
                                    "fill": False, "opacity": 0.6}},
            ),
            dl.GeoJSON(
                id="hex-selected",
                data=_EMPTY_FC,
                options={"style": {"color": SELECTED_STROKE, "weight": 3,
                                    "fill": False, "opacity": 1.0}},
            ),
            dl.LayerGroup(id="marker-layer"),
        ],
        center=[39.8283, -98.5795],
        zoom=4,
        style={"height": "100%", "width": "100%"},
    ),
    style={"flex": "1 1 auto", "minWidth": 0},
)

_side_panel = html.Div(
    id="side-panel",
    children=html.Div("Click a hex to see its SSURGO polygon details.",
                      style={"color": "#666", "padding": "8px"}),
    style={"width": "340px", "padding": "16px", "background": "#fafafa",
           "borderLeft": "1px solid #ddd", "overflowY": "auto",
           "boxSizing": "border-box"},
)

app.layout = html.Div(
    [
        dcc.Store(id="grid-store"),
        dcc.Store(id="poly-store"),
        html.Div(
            [_form, _map, _side_panel],
            style={"display": "flex", "height": "100vh",
                   "fontFamily": "Inter, system-ui, sans-serif"},
        ),
    ],
)


def _viewport(lat: float, lon: float, radius: float) -> dict:
    return {"center": [lat, lon], "zoom": _zoom_for_radius(radius),
            "transition": "setView"}


@app.callback(
    Output("hex-data", "data"),
    Output("hex-water", "data"),
    Output("hex-nodata", "data"),
    Output("hex-selected", "data"),
    Output("marker-layer", "children"),
    Output("leaflet-map", "viewport"),
    Output("status-msg", "children"),
    Output("grid-store", "data"),
    Output("poly-store", "data"),
    Input("run-button", "n_clicks"),
    State("lat-input", "value"),
    State("lon-input", "value"),
    State("radius-input", "value"),
    prevent_initial_call=True,
)
def _run_analysis(n_clicks, lat, lon, radius):
    empty = _EMPTY_FC
    if lat is None or lon is None:
        return (empty, empty, empty, empty, [], no_update,
                "Enter both latitude and longitude.", None, empty)
    try:
        lat = float(lat); lon = float(lon); radius = float(radius or 1.0)
    except (TypeError, ValueError):
        return (empty, empty, empty, empty, [], no_update,
                "Coordinates must be numeric.", None, empty)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return (empty, empty, empty, empty, [], no_update,
                "Coordinates out of range.", None, empty)
    if radius <= 0 or radius > MAX_RADIUS_MILES:
        return (empty, empty, empty, empty, [], no_update,
                f"Radius must be between 0.1 and {MAX_RADIUS_MILES} mi.",
                None, empty)

    try:
        result = build_grid(lon, lat, radius)
    except Exception as e:
        return (empty, empty, empty, empty, [], no_update,
                f"SSURGO query failed: {e}", None, empty)

    polys_seen = {v.mukey: v for v in result.cells.values() if v is not None}
    if not polys_seen:
        msg = ("No SSURGO polygons here, probably outside the continental US, "
               "in the ocean, or in unmapped territory.")
        marker = [dl.Marker(position=[lat, lon],
                             children=dl.Tooltip("No soil data"))]
        return (empty, empty, empty, empty, marker,
                _viewport(lat, lon, radius), msg, None, empty)

    overlaps = result.cell_overlaps
    data_fc = _grid_to_geojson(result.cells, overlaps, polys_seen, "data")
    water_fc = _grid_to_geojson(result.cells, overlaps, polys_seen, "water")
    nodata_fc = _grid_to_geojson(result.cells, overlaps, polys_seen, "nodata")
    poly_fc = _polygons_to_geojson(result.geometries, polys_seen)

    n_data = len(data_fc["features"])
    n_water = len(water_fc["features"])
    n_nodata = len(nodata_fc["features"])
    marker = [dl.Marker(position=[lat, lon],
                         children=dl.Tooltip(f"Center ({lat:.4f}, {lon:.4f})"))]

    parts = [f"{n_data} hexes with soil data"]
    if n_water:
        parts.append(f"{n_water} water")
    if n_nodata:
        parts.append(f"{n_nodata} other no-data")
    status = (", ".join(parts) +
              f". {len(polys_seen)} unique SSURGO mapunit(s).")
    store_payload: dict[str, Any] = {
        mukey: _polygon_payload(p) for mukey, p in polys_seen.items()
    }
    return (data_fc, water_fc, nodata_fc, empty, marker,
            _viewport(lat, lon, radius), status, store_payload, poly_fc)


@app.callback(
    Output("poly-outline-layer", "data"),
    Input("show-outlines", "value"),
    Input("poly-store", "data"),
)
def _toggle_outlines(show_values, poly_fc):
    if not show_values or "on" not in show_values:
        return _EMPTY_FC
    return poly_fc or _EMPTY_FC


def _render_hex_coverage(overlap: list[dict]) -> Any:
    """the per-hex coverage block: 'X% [muname]' for every polygon the
    clicked hex overlaps."""
    if not overlap:
        return html.Div(
            "No SSURGO polygon overlaps this hex.",
            style={"fontSize": "12px", "color": "#666"},
        )
    rows = []
    accounted = 0.0
    for entry in overlap:
        pct = entry["fraction"] * 100.0
        accounted += entry["fraction"]
        rows.append(html.Div(
            [
                html.Span(f"{pct:.0f}% " if pct >= 1 else f"{pct:.1f}% ",
                          style={"fontVariantNumeric": "tabular-nums",
                                 "color": "#1a7d3a" if entry.get("has_data")
                                          else "#666",
                                 "fontWeight": 600,
                                 "marginRight": "6px"}),
                html.Span(entry.get("muname") or f"mukey {entry['mukey']}"),
            ],
            style={"fontSize": "13px", "marginBottom": "2px"},
        ))
    gap = 1.0 - accounted
    if gap > 0.005:
        rows.append(html.Div(
            f"{gap*100:.0f}% outside any SSURGO polygon",
            style={"fontSize": "12px", "color": "#888",
                   "marginTop": "2px"},
        ))
    return html.Div(rows)


def _render_polygon_block(payload: dict, hex_fraction: Optional[float]) -> Any:
    """one polygon section: header, composition, horizons."""
    if not payload:
        return html.Div("No data available for this polygon.",
                         style={"color": "#666", "fontSize": "13px"})
    pct_label = (f"{hex_fraction*100:.0f}% of hex"
                  if hex_fraction is not None and hex_fraction >= 0.01
                  else (f"{hex_fraction*100:.1f}% of hex"
                         if hex_fraction is not None else ""))
    header_color = "#1a7d3a" if payload.get("has_data") else "#a32"
    items: list[Any] = [
        html.Div(pct_label,
                 style={"fontSize": "12px", "color": header_color,
                        "fontWeight": 700, "marginBottom": "2px"}),
        html.H3(payload.get("muname") or "(unnamed map unit)",
                style={"margin": "0 0 4px 0", "fontSize": "16px"}),
        html.Div(f"mukey {payload['mukey']} · {payload.get('survey_area') or ''} "
                 f"({payload.get('area_symbol') or ''})",
                 style={"fontSize": "12px", "color": "#666",
                        "marginBottom": "4px"}),
        html.Div(f"Map unit total in survey area: "
                 f"{payload.get('total_acres')} acres",
                 style={"fontSize": "12px", "color": "#666"}),
        html.Div(("Polygon has usable soil data."
                  if payload.get("has_data") else
                  "Polygon flagged no-data (urban / water / null props)."),
                 style={"fontSize": "12px",
                        "color": header_color,
                        "marginTop": "4px"}),
        html.Div("Composition (across the polygon, not this hex):",
                 style={"fontSize": "12px", "color": "#666",
                        "marginTop": "6px", "fontStyle": "italic"}),
    ]
    for c in payload.get("components", []):
        major = " ⭐" if c.get("is_major") else ""
        items.append(html.Div(
            [
                html.Div(f"{c['name']} ({c.get('pct')}%){major}",
                         style={"fontWeight": 600}),
                html.Div(f"Drainage: {c.get('drainage_class') or '-'}",
                         style={"fontSize": "12px", "color": "#444"}),
                html.Div(f"Taxonomy: {c.get('taxonomic_order') or '-'} / "
                         f"{c.get('taxonomic_suborder') or '-'}",
                         style={"fontSize": "12px", "color": "#444"}),
                *[html.Div(
                    [
                        html.Div(f"Horizon {h.get('name') or '-'}: "
                                 f"{h.get('top_cm')}–{h.get('bottom_cm')} cm",
                                 style={"fontSize": "12px",
                                        "marginTop": "4px"}),
                        html.Div(
                            f"OM {h.get('om_pct') if h.get('om_pct') is not None else '-'}%, "
                            f"pH {h.get('ph') if h.get('ph') is not None else '-'}, "
                            f"sand {h.get('sand_pct') if h.get('sand_pct') is not None else '-'}%, "
                            f"clay {h.get('clay_pct') if h.get('clay_pct') is not None else '-'}%",
                            style={"fontSize": "12px", "color": "#444"}),
                    ],
                    style={"marginLeft": "12px"},
                ) for h in c.get("horizons", [])],
            ],
            style={"marginBottom": "8px"},
        ))
    return html.Div(
        items,
        style={"padding": "10px", "marginBottom": "12px",
               "background": "#fff", "border": "1px solid #e3e3e3",
               "borderRadius": "4px"},
    )


def _render_polygon_detail(
    chosen_payload: Optional[dict],
    overlap: Optional[list[dict]] = None,
    store: Optional[dict] = None,
    h3_id: Optional[str] = None,
) -> Any:
    """the full side panel: hex coverage list plus one polygon block per
    overlapping polygon (ordered by hex fraction desc)."""
    overlap = overlap or []
    store = store or {}
    sections: list[Any] = [
        html.H4("This hex", style={"margin": "0 0 6px 0"}),
    ]
    if h3_id:
        try:
            clat, clon = h3.cell_to_latlng(h3_id)
            sections.append(html.Div(
                f"Center: {clat:.5f}, {clon:.5f}",
                style={"fontSize": "12px", "color": "#666",
                       "marginBottom": "4px",
                       "fontVariantNumeric": "tabular-nums"},
            ))
        except Exception:
            pass
    sections.append(_render_hex_coverage(overlap))
    sections.append(html.Hr())
    if not overlap:
        if chosen_payload:
            sections.append(_render_polygon_block(chosen_payload, None))
        return html.Div(sections)
    for entry in overlap:
        payload = store.get(str(entry["mukey"])) if entry.get("mukey") else None
        if payload is None and chosen_payload is not None \
                and str(entry.get("mukey")) == str(chosen_payload.get("mukey")):
            payload = chosen_payload
        sections.append(_render_polygon_block(payload, entry.get("fraction")))
    return html.Div(sections)


@app.callback(
    Output("side-panel", "children"),
    Output("hex-selected", "data", allow_duplicate=True),
    Input("hex-data", "n_clicks"),
    Input("hex-water", "n_clicks"),
    Input("hex-nodata", "n_clicks"),
    State("hex-data", "clickData"),
    State("hex-water", "clickData"),
    State("hex-nodata", "clickData"),
    State("grid-store", "data"),
    prevent_initial_call=True,
)
def _on_hex_click(n_data, n_water, n_nodata,
                   click_data, click_water, click_nodata, store):
    ctx = dash.callback_context
    if not ctx.triggered:
        return no_update, no_update
    triggered = ctx.triggered[0]["prop_id"].split(".")[0]
    payload_click = {
        "hex-data": click_data,
        "hex-water": click_water,
        "hex-nodata": click_nodata,
    }.get(triggered)
    if not payload_click:
        return no_update, no_update
    props = (payload_click.get("properties")
              or (payload_click.get("feature") or {}).get("properties")
              or {})
    overlap = props.get("overlap") or []
    mukey = props.get("mukey")
    h3_id = props.get("h3")
    highlight_fc = _EMPTY_FC
    if h3_id:
        highlight_fc = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": hex_to_geojson(h3_id),
                "properties": {"h3": h3_id},
            }],
        }
    if not mukey and not overlap:
        return (html.Div(
            "Hex has no SSURGO polygon, likely outside any mapped area.",
            style={"color": "#666", "padding": "8px"}), highlight_fc)
    payload = (store or {}).get(str(mukey)) if mukey else None
    return (_render_polygon_detail(payload, overlap, store, h3_id),
            highlight_fc)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8050, debug=False)
