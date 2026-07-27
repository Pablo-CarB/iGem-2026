from __future__ import annotations

from dataclasses import asdict
from typing import Any, Optional

import dash
import dash_leaflet as dl
import h3
from dash import Input, Output, State, dcc, html, no_update
from dash_extensions.javascript import assign
from shapely.geometry import mapping as shapely_mapping
from shapely.geometry.base import BaseGeometry

from config import MAX_RADIUS_MILES
from hex_grid import build_grid, hex_to_geojson
from openmeteo_client import (
    WEATHER_CODE_LABELS,
    fetch_current_weather,
    fetch_recent_history,
    fetch_soil_temperature,
)
from scoring import (
    DEFAULT_DEPTH_BAND,
    heatmap_color,
    heatmap_text_color,
    retention_breakdown,
    viability_breakdown,
)
from soil_parser import Component, Horizon, SoilPolygon

DATA_COLOR = "#88c070"
DATA_STROKE = "#3d6b2e"
WATER_COLOR = "#4a90b8"
NODATA_COLOR = "#9aa0a6"
OUTLINE_COLOR = "#222222"
SELECTED_STROKE = "#ff6b35"
NO_SCORE_COLOR = "#cccccc"


HEX_DATA_STYLE_FN = assign(
    """function(feature){
        const fc = feature.properties.fillColor;
        if (fc) {
            return {color: '#222222', weight: 0.6, fillColor: fc,
                    fillOpacity: 0.7, opacity: 0.9};
        }
        return {color: '#3d6b2e', weight: 1.0, fillColor: '#88c070',
                fillOpacity: 0.5, opacity: 0.9};
    }"""
)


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
    """featurecollection of hexes for the water or nodata categories.

    'water' = polygons whose name/top component reads as water.
    'nodata' = everything else without usable soil data (urban, rock,
    pits, null props, no overlap).

    each feature carries an `overlap` property: every polygon intersecting
    the hex (sorted by fraction desc), so the side panel can list
    "X% [muname]" per hex.
    """
    features = []
    for h3_id, poly in grid.items():
        is_water = _is_water_polygon(poly)
        if category == "water":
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


def _overlap_list_for(
    h3_id: str,
    overlaps: dict[str, dict[str, float]],
    polys: dict[str, SoilPolygon],
) -> list[dict]:
    """sorted overlap list for one hex (descending fraction)."""
    return sorted(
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


def _hex_store_to_geojson(hex_store: Optional[dict], view_mode: str) -> dict:
    """build the hex-data featurecollection from hex-store + view mode."""
    if not hex_store:
        return {"type": "FeatureCollection", "features": []}
    features = []
    for h3_id, info in hex_store.items():
        props = {
            "h3": h3_id,
            "mukey": info.get("mukey"),
            "muname": info.get("muname"),
            "has_data": True,
            "overlap": info.get("overlap") or [],
            "retention": info.get("retention"),
            "viability": info.get("viability"),
            "retention_breakdown": info.get("retention_breakdown"),
            "viability_breakdown": info.get("viability_breakdown"),
        }
        if view_mode == "retention":
            color = heatmap_color(info.get("retention"))
            props["fillColor"] = color or NO_SCORE_COLOR
        elif view_mode == "viability":
            color = heatmap_color(info.get("viability"))
            props["fillColor"] = color or NO_SCORE_COLOR
        features.append({
            "type": "Feature",
            "geometry": hex_to_geojson(h3_id),
            "properties": props,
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
        html.Div("Click the map to set a location, or type coordinates:",
                 style={"fontSize": "12px", "color": "#888",
                        "marginBottom": "6px"}),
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
        html.Label("View", style={"marginTop": "10px"}),
        dcc.RadioItems(
            id="view-mode",
            options=[
                {"label": " Categories", "value": "category"},
                {"label": " Retention", "value": "retention"},
                {"label": " Viability", "value": "viability"},
            ],
            value="category",
            style={"fontSize": "13px"},
        ),
        html.Label("Depth band (cm)", style={"marginTop": "10px"}),
        dcc.RangeSlider(
            id="depth-band",
            min=0, max=30, step=5,
            value=[0, 5],
            marks={i: str(i) for i in range(0, 31, 5)},
            allowCross=False,
            tooltip={"placement": "bottom", "always_visible": False},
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
    [
    dl.Map(
        id="leaflet-map",
        children=[
            dl.TileLayer(
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                attribution=("&copy; <a href='https://www.openstreetmap.org/"
                             "copyright'>OpenStreetMap</a>"),
            ),
            dl.Pane(name="outline-pane",
                     style={"zIndex": 450, "pointerEvents": "none"}),
            dl.Pane(name="selected-pane",
                     style={"zIndex": 460, "pointerEvents": "none"}),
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
                options={"style": HEX_DATA_STYLE_FN},
            ),
            dl.GeoJSON(
                id="poly-outline-layer",
                data=_EMPTY_FC,
                options={"pane": "outline-pane",
                          "style": {"color": OUTLINE_COLOR, "weight": 2.2,
                                     "fill": False, "opacity": 1.0}},
            ),
            dl.GeoJSON(
                id="hex-selected",
                data=_EMPTY_FC,
                options={"pane": "selected-pane",
                          "style": {"color": SELECTED_STROKE, "weight": 3,
                                     "fill": False, "opacity": 1.0}},
            ),
            dl.LayerGroup(id="marker-layer"),
        ],
        center=[39.8283, -98.5795],
        zoom=4,
        style={"height": "100%", "width": "100%"},
    ),
    html.Div(
        id="map-weather-badge",
        style={"position": "absolute", "top": "10px", "right": "10px",
               "zIndex": 1000, "background": "rgba(255,255,255,0.95)",
               "border": "1px solid #ccc", "borderRadius": "6px",
               "padding": "8px 10px", "boxShadow": "0 1px 4px rgba(0,0,0,0.2)",
               "pointerEvents": "none", "display": "none"},
    ),
    ],
    style={"flex": "1 1 auto", "minWidth": 0, "position": "relative"},
)

_side_panel = html.Div(
    [
        html.Div(id="point-info", style={"marginBottom": "12px"}),
        html.Div(
            id="side-panel",
            children=html.Div("Click a hex to see its SSURGO polygon details.",
                              style={"color": "#666", "padding": "8px"}),
        ),
    ],
    style={"width": "340px", "padding": "16px", "background": "#fafafa",
           "borderLeft": "1px solid #ddd", "overflowY": "auto",
           "boxSizing": "border-box"},
)

app.layout = html.Div(
    [
        dcc.Store(id="grid-store"),
        dcc.Store(id="poly-store"),
        dcc.Store(id="hex-base-store"),
        dcc.Store(id="hex-store"),
        dcc.Store(id="point-info-store"),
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


def _parse_depth_band(value) -> tuple[float, float]:
    """coerce a [top, bot] list (from the range slider) into a clean
    (top, bot) tuple. enforces 0 <= top < bot; falls back to default."""
    try:
        top, bot = float(value[0]), float(value[1])
    except (TypeError, ValueError, IndexError):
        return DEFAULT_DEPTH_BAND
    if top < 0 or bot <= top:
        return DEFAULT_DEPTH_BAND
    return (top, bot)


CACHE_DEPTH_TOP: float = 0.0
CACHE_DEPTH_BOT: float = 30.0


def _polygon_from_payload(d: dict) -> SoilPolygon:
    """rebuild a SoilPolygon from a serialized grid-store entry."""
    return SoilPolygon(
        mukey=d.get("mukey") or "",
        map_unit_name=d.get("muname"),
        survey_area=d.get("survey_area"),
        area_symbol=d.get("area_symbol"),
        total_acres=d.get("total_acres"),
        has_data=bool(d.get("has_data", False)),
        components=[
            Component(
                cokey=c.get("cokey") or "",
                name=c.get("name"),
                pct=c.get("pct"),
                is_major=bool(c.get("is_major", False)),
                drainage_class=c.get("drainage_class"),
                taxonomic_order=c.get("taxonomic_order"),
                taxonomic_suborder=c.get("taxonomic_suborder"),
                horizons=[
                    Horizon(
                        name=h.get("name"),
                        top_cm=h.get("top_cm"),
                        bottom_cm=h.get("bottom_cm"),
                        om_pct=h.get("om_pct"),
                        ph=h.get("ph"),
                        sand_pct=h.get("sand_pct"),
                        clay_pct=h.get("clay_pct"),
                    )
                    for h in (c.get("horizons") or [])
                ],
            )
            for c in (d.get("components") or [])
        ],
    )


@app.callback(
    Output("lat-input", "value"),
    Output("lon-input", "value"),
    Output("marker-layer", "children", allow_duplicate=True),
    Output("leaflet-map", "viewport", allow_duplicate=True),
    Input("leaflet-map", "clickData"),
    State("radius-input", "value"),
    prevent_initial_call=True,
)
def _on_map_click(click_data, radius):
    """clicking the map sets lat/lon and drops a preview marker + recenters,
    so the click is visibly confirmed before 'Run analysis' is pressed."""
    if not click_data or "latlng" not in click_data:
        return no_update, no_update, no_update, no_update
    latlng = click_data["latlng"]
    # leaflet's click event gives a LatLng object ({lat, lng}), not a
    # [lat, lon] pair, despite what dash-leaflet's generated type stubs
    # suggest ("typing is indicative") -- handle both shapes defensively.
    if isinstance(latlng, dict):
        lat, lon = latlng.get("lat"), latlng.get("lng")
    else:
        lat, lon = latlng[0], latlng[1]
    if lat is None or lon is None:
        return no_update, no_update, no_update, no_update
    lat, lon = round(float(lat), 5), round(float(lon), 5)
    try:
        radius = float(radius or 1.0)
    except (TypeError, ValueError):
        radius = 1.0
    marker = [dl.Marker(position=[lat, lon],
                         children=dl.Tooltip("Picked — click Run analysis"))]
    return lat, lon, marker, _viewport(lat, lon, radius)


@app.callback(
    Output("hex-water", "data"),
    Output("hex-nodata", "data"),
    Output("hex-selected", "data"),
    Output("marker-layer", "children", allow_duplicate=True),
    Output("leaflet-map", "viewport", allow_duplicate=True),
    Output("status-msg", "children"),
    Output("grid-store", "data"),
    Output("poly-store", "data"),
    Output("hex-base-store", "data"),
    Output("point-info-store", "data"),
    Input("run-button", "n_clicks"),
    State("lat-input", "value"),
    State("lon-input", "value"),
    State("radius-input", "value"),
    prevent_initial_call=True,
)
def _run_analysis(n_clicks, lat, lon, radius):
    empty = _EMPTY_FC
    if lat is None or lon is None:
        return (empty, empty, empty, [], no_update,
                "Enter both latitude and longitude.", None, empty, None, None)
    try:
        lat = float(lat); lon = float(lon); radius = float(radius or 1.0)
    except (TypeError, ValueError):
        return (empty, empty, empty, [], no_update,
                "Coordinates must be numeric.", None, empty, None, None)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return (empty, empty, empty, [], no_update,
                "Coordinates out of range.", None, empty, None, None)
    if radius <= 0 or radius > MAX_RADIUS_MILES:
        return (empty, empty, empty, [], no_update,
                f"Radius must be between 0.1 and {MAX_RADIUS_MILES} mi.",
                None, empty, None, None)

    try:
        result = build_grid(lon, lat, radius,
                              depth_top=CACHE_DEPTH_TOP,
                              depth_bot=CACHE_DEPTH_BOT)
    except Exception as e:
        return (empty, empty, empty, [], no_update,
                f"SSURGO query failed: {e}", None, empty, None, None)

    point_info: dict[str, Any] = {"lat": lat, "lon": lon}
    try:
        point_info["soil_temperature"] = fetch_soil_temperature(lat, lon)
    except Exception:
        point_info["soil_temperature"] = None
    try:
        point_info["current_weather"] = fetch_current_weather(lat, lon)
    except Exception:
        point_info["current_weather"] = None
    try:
        point_info["recent_history"] = fetch_recent_history(lat, lon,
                                                              past_days=14)
    except Exception:
        point_info["recent_history"] = None

    weather_line = _marker_weather_summary(point_info.get("current_weather"))

    polys_seen = {v.mukey: v for v in result.cells.values() if v is not None}
    if not polys_seen:
        msg = ("No SSURGO polygons here, probably outside the continental US, "
               "in the ocean, or in unmapped territory.")
        tooltip_text = "No soil data"
        if weather_line:
            tooltip_text += f" — {weather_line}"
        marker = [dl.Marker(position=[lat, lon],
                             children=dl.Tooltip(tooltip_text))]
        return (empty, empty, empty, marker,
                _viewport(lat, lon, radius), msg, None, empty, None,
                point_info)

    overlaps = result.cell_overlaps
    water_fc = _grid_to_geojson(result.cells, overlaps, polys_seen, "water")
    nodata_fc = _grid_to_geojson(result.cells, overlaps, polys_seen, "nodata")
    poly_fc = _polygons_to_geojson(result.geometries, polys_seen)

    hex_base: dict[str, dict] = {}
    for h3_id, poly in result.cells.items():
        if poly is None or not poly.has_data:
            continue
        if _is_water_polygon(poly):
            continue
        hex_base[h3_id] = {
            "mukey": poly.mukey,
            "muname": poly.map_unit_name,
            "overlap": _overlap_list_for(h3_id, overlaps, polys_seen),
        }

    n_data = len(hex_base)
    n_water = len(water_fc["features"])
    n_nodata = len(nodata_fc["features"])
    tooltip_text = f"Center ({lat:.4f}, {lon:.4f})"
    if weather_line:
        tooltip_text += f" — {weather_line}"
    marker = [dl.Marker(position=[lat, lon],
                         children=dl.Tooltip(tooltip_text))]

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
    return (water_fc, nodata_fc, empty, marker,
            _viewport(lat, lon, radius), status, store_payload, poly_fc,
            hex_base, point_info)


@app.callback(
    Output("hex-store", "data"),
    Input("depth-band", "value"),
    Input("hex-base-store", "data"),
    State("grid-store", "data"),
)
def _score_hexes(depth_value, hex_base, grid_store):
    """recompute per-hex scores at the current depth band from the cached
    polygons. fires whenever the slider moves or a fresh analysis populates
    hex-base-store."""
    if not hex_base or not grid_store:
        return None
    band = _parse_depth_band(depth_value)
    polys: dict[str, SoilPolygon] = {
        mk: _polygon_from_payload(d) for mk, d in grid_store.items()
    }
    score_cache: dict[str, tuple[Optional[dict], Optional[dict]]] = {}
    out: dict[str, dict] = {}
    for h3_id, info in hex_base.items():
        mk = info.get("mukey")
        if not mk:
            continue
        if mk not in score_cache:
            poly = polys.get(mk)
            score_cache[mk] = (
                retention_breakdown(poly, band) if poly else None,
                viability_breakdown(poly, band) if poly else None,
            )
        ret_b, via_b = score_cache[mk]
        out[h3_id] = {
            "mukey": mk,
            "muname": info.get("muname"),
            "overlap": info.get("overlap") or [],
            "retention": ret_b["aggregate"] if ret_b else None,
            "viability": via_b["aggregate"] if via_b else None,
            "retention_breakdown": ret_b,
            "viability_breakdown": via_b,
        }
    return out


@app.callback(
    Output("hex-data", "data"),
    Input("view-mode", "value"),
    Input("hex-store", "data"),
)
def _apply_view_mode(view_mode, hex_store):
    return _hex_store_to_geojson(hex_store, view_mode or "category")


@app.callback(
    Output("poly-outline-layer", "data"),
    Input("show-outlines", "value"),
    Input("poly-store", "data"),
)
def _toggle_outlines(show_values, poly_fc):
    if not show_values or "on" not in show_values:
        return _EMPTY_FC
    return poly_fc or _EMPTY_FC


_SOIL_TEMP_DEPTH_LABELS: dict[str, str] = {
    "soil_temperature_0cm": "0 cm",
    "soil_temperature_6cm": "6 cm",
    "soil_temperature_18cm": "18 cm",
    "soil_temperature_54cm": "54 cm",
}

_SOIL_MOISTURE_DEPTH_LABELS: dict[str, str] = {
    "soil_moisture_0_to_1cm": "0-1 cm",
    "soil_moisture_1_to_3cm": "1-3 cm",
    "soil_moisture_3_to_9cm": "3-9 cm",
    "soil_moisture_9_to_27cm": "9-27 cm",
    "soil_moisture_27_to_81cm": "27-81 cm",
}


def _marker_weather_summary(cw: Optional[dict]) -> str:
    """one-line 'condition, temp, humidity' summary for the map marker
    tooltip; empty string if unavailable."""
    if not cw:
        return ""
    code = cw.get("weather_code")
    condition = WEATHER_CODE_LABELS.get(int(code)) if code is not None \
        else None
    temp = cw.get("temperature_2m")
    rh = cw.get("relative_humidity_2m")
    bits = [b for b in (
        condition,
        f"{temp:.1f}°C" if temp is not None else None,
        f"{rh:.0f}% RH" if rh is not None else None,
    ) if b]
    return " · ".join(bits)


def _kv_row(label: str, value: str) -> Any:
    return html.Div(
        [
            html.Span(f"{label}: ", style={"color": "#666"}),
            html.Span(value, style={"color": "#222", "fontWeight": 500,
                                     "fontVariantNumeric": "tabular-nums"}),
        ],
        style={"fontSize": "12px", "marginLeft": "8px"},
    )


def _section_header(label: str) -> Any:
    return html.Div(label, style={"fontSize": "12px", "color": "#444",
                                   "fontWeight": 600, "marginTop": "6px"})


def _render_current_weather(cw: Optional[dict]) -> list[Any]:
    if cw is None:
        return [html.Div("Current weather: open-meteo unavailable",
                          style={"fontSize": "12px", "color": "#888"})]
    if not cw:
        return []
    rows = [_section_header("Current weather")]
    code = cw.get("weather_code")
    condition = WEATHER_CODE_LABELS.get(int(code)) if code is not None \
        else None
    rows.append(_kv_row("Condition", condition or "n/a"))
    temp = cw.get("temperature_2m")
    rows.append(_kv_row("Temperature",
                         f"{temp:.1f}°C" if temp is not None else "n/a"))
    rh = cw.get("relative_humidity_2m")
    rows.append(_kv_row("Humidity", f"{rh:.0f}%" if rh is not None
                         else "n/a"))
    precip = cw.get("precipitation")
    rows.append(_kv_row("Precipitation", f"{precip:.1f} mm"
                         if precip is not None else "n/a"))
    wind_speed = cw.get("wind_speed_10m")
    wind_dir = cw.get("wind_direction_10m")
    if wind_speed is not None:
        wind_str = f"{wind_speed:.1f} km/h"
        if wind_dir is not None:
            wind_str += f" @ {wind_dir:.0f}°"
    else:
        wind_str = "n/a"
    rows.append(_kv_row("Wind", wind_str))
    cloud = cw.get("cloud_cover")
    rows.append(_kv_row("Cloud cover", f"{cloud:.0f}%" if cloud is not None
                         else "n/a"))
    moisture_rows = [
        (label, cw.get(key)) for key, label in
        _SOIL_MOISTURE_DEPTH_LABELS.items()
    ]
    if any(v is not None for _, v in moisture_rows):
        rows.append(_section_header("Soil moisture (m³/m³)"))
        for label, v in moisture_rows:
            rows.append(_kv_row(label, f"{v:.3f}" if v is not None
                                 else "n/a"))
    return rows


def _render_recent_history(history: Optional[dict]) -> list[Any]:
    if history is None:
        return [html.Div("Recent history: open-meteo unavailable",
                          style={"fontSize": "12px", "color": "#888"})]
    if not history or not history.get("time"):
        return []
    n_days = len(history["time"])
    precip = [v for v in history.get("precipitation_sum") or []
              if v is not None]
    et0 = [v for v in history.get("et0_fao_evapotranspiration") or []
           if v is not None]
    tmax = [v for v in history.get("temperature_2m_max") or []
            if v is not None]
    tmin = [v for v in history.get("temperature_2m_min") or []
            if v is not None]
    tmean = [v for v in history.get("temperature_2m_mean") or []
             if v is not None]
    rows = [_section_header(f"Last {n_days} days")]
    rows.append(_kv_row("Total precipitation",
                         f"{sum(precip):.1f} mm" if precip else "n/a"))
    rows.append(_kv_row("Total ET₀",
                         f"{sum(et0):.1f} mm" if et0 else "n/a"))
    if tmin and tmax:
        rows.append(_kv_row("Temp range",
                             f"{min(tmin):.1f}–{max(tmax):.1f}°C"))
    if tmean:
        rows.append(_kv_row("Mean temp",
                             f"{sum(tmean) / len(tmean):.1f}°C"))
    return rows


def _render_point_info(data: Optional[dict]) -> Any:
    """top of the side panel: data tied to the query center, not any one
    hex (soil temperature, current weather, and recent daily history from
    open-meteo)."""
    if not data:
        return None
    sections: list[Any] = [
        html.H4("At this location",
                style={"margin": "0 0 4px 0"}),
        html.Div(
            f"{data.get('lat'):.4f}, {data.get('lon'):.4f}",
            style={"fontSize": "12px", "color": "#666",
                   "marginBottom": "6px",
                   "fontVariantNumeric": "tabular-nums"},
        ),
    ]
    soil_t = data.get("soil_temperature")
    if soil_t is None:
        sections.append(html.Div(
            "Soil temperature: open-meteo unavailable",
            style={"fontSize": "12px", "color": "#888"}))
    elif soil_t:
        sections.append(html.Div("Soil temperature",
                                   style={"fontSize": "12px",
                                          "color": "#444",
                                          "fontWeight": 600}))
        for key, label in _SOIL_TEMP_DEPTH_LABELS.items():
            v = soil_t.get(key)
            sections.append(_kv_row(
                label, f"{v:.1f}°C" if v is not None else "n/a"))
    sections.extend(_render_current_weather(data.get("current_weather")))
    sections.extend(_render_recent_history(data.get("recent_history")))
    return html.Div(
        sections,
        style={"padding": "8px 10px",
               "background": "#fff", "border": "1px solid #e3e3e3",
               "borderRadius": "4px"},
    )


@app.callback(
    Output("point-info", "children"),
    Input("point-info-store", "data"),
)
def _populate_point_info(data):
    return _render_point_info(data)


_MAP_BADGE_BASE_STYLE: dict[str, Any] = {
    "position": "absolute", "top": "10px", "right": "10px",
    "zIndex": 1000, "background": "rgba(255,255,255,0.95)",
    "border": "1px solid #ccc", "borderRadius": "6px",
    "padding": "8px 10px", "boxShadow": "0 1px 4px rgba(0,0,0,0.2)",
    "pointerEvents": "none", "fontSize": "12px",
}


def _render_map_weather_badge(data: Optional[dict]) -> tuple[Any, dict]:
    """compact always-visible weather readout overlaid on the map itself
    (as opposed to the hover tooltip / side panel), so current conditions
    are an actual visual, not something you have to go looking for."""
    hidden_style = {**_MAP_BADGE_BASE_STYLE, "display": "none"}
    if not data:
        return None, hidden_style
    cw = data.get("current_weather")
    if not cw:
        return None, hidden_style
    code = cw.get("weather_code")
    condition = WEATHER_CODE_LABELS.get(int(code)) if code is not None \
        else None
    temp = cw.get("temperature_2m")
    rh = cw.get("relative_humidity_2m")
    children = html.Div([
        html.Div(condition or "Current weather",
                 style={"fontWeight": 600, "color": "#222"}),
        html.Div(
            f"{temp:.1f}°C" if temp is not None else "n/a",
            style={"fontSize": "18px", "fontWeight": 700, "color": "#222"},
        ),
        html.Div(f"Humidity {rh:.0f}%" if rh is not None else "",
                 style={"color": "#666"}),
    ])
    return children, {**_MAP_BADGE_BASE_STYLE, "display": "block"}


@app.callback(
    Output("map-weather-badge", "children"),
    Output("map-weather-badge", "style"),
    Input("point-info-store", "data"),
)
def _populate_map_weather_badge(data):
    return _render_map_weather_badge(data)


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
    """one collapsible polygon section: summary always visible, body hidden
    until the user clicks to expand."""
    if not payload:
        return html.Div("No data available for this polygon.",
                         style={"color": "#666", "fontSize": "13px"})
    pct_label = (f"{hex_fraction*100:.0f}% of hex"
                  if hex_fraction is not None and hex_fraction >= 0.01
                  else (f"{hex_fraction*100:.1f}% of hex"
                         if hex_fraction is not None else ""))
    header_color = "#1a7d3a" if payload.get("has_data") else "#a32"
    summary = html.Summary(
        [
            html.Span(pct_label,
                       style={"color": header_color, "fontWeight": 700,
                              "fontVariantNumeric": "tabular-nums",
                              "marginRight": "8px"}) if pct_label else "",
            html.Span(payload.get("muname") or "(unnamed map unit)",
                       style={"fontWeight": 600, "color": "#222"}),
        ],
        style={"cursor": "pointer", "padding": "4px 0",
               "fontSize": "13px", "userSelect": "none"},
    )
    body: list[Any] = [
        html.Div(f"mukey {payload['mukey']} · {payload.get('survey_area') or ''} "
                 f"({payload.get('area_symbol') or ''})",
                 style={"fontSize": "12px", "color": "#666",
                        "marginTop": "6px"}),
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
        body.append(html.Div(
            [
                html.Div(f"{c['name']} ({c.get('pct')}%)",
                         style={"fontWeight": 600}),
                html.Div(f"Drainage: {c.get('drainage_class') or '-'}",
                         style={"fontSize": "12px", "color": "#444"}),
                *[html.Div(
                    [
                        html.Div(f"Horizon {h.get('name') or '-'}: "
                                 f"{h.get('top_cm')}–{h.get('bottom_cm')} cm",
                                 style={"fontSize": "12px",
                                        "marginTop": "4px"}),
                        html.Div(
                            f"OM {h.get('om_pct') if h.get('om_pct') is not None else '-'}%, "
                            f"pH {h.get('ph') if h.get('ph') is not None else '-'}",
                            style={"fontSize": "12px", "color": "#444"}),
                    ],
                    style={"marginLeft": "12px"},
                ) for h in c.get("horizons", [])],
            ],
            style={"marginBottom": "8px", "marginTop": "4px"},
        ))
    return html.Details(
        [summary, html.Div(body, style={"paddingTop": "6px"})],
        style={"padding": "8px 10px", "marginBottom": "8px",
               "background": "#fff", "border": "1px solid #e3e3e3",
               "borderRadius": "4px"},
    )


def _fmt_pct(v: Optional[float]) -> str:
    return f"{v*100:.0f}%" if v is not None else "n/a"


def _render_score_block(title: str,
                         aggregate: Optional[float],
                         breakdown: Optional[dict]) -> Any:
    """one score with its factor breakdown."""
    color = heatmap_text_color(aggregate) or "#444"
    rows: list[Any] = [
        html.Div(
            [
                html.Span(title, style={"color": "#222",
                                          "fontWeight": 600,
                                          "marginRight": "6px"}),
                html.Span(_fmt_pct(aggregate),
                          style={"fontWeight": 700, "color": color,
                                 "fontVariantNumeric": "tabular-nums"}),
            ],
            style={"fontSize": "13px"},
        ),
    ]
    if breakdown and breakdown.get("factors"):
        for f in breakdown["factors"]:
            fscore = f.get("score")
            fcolor = heatmap_text_color(fscore) or "#444"
            rows.append(html.Div(
                [
                    html.Span("- ", style={"color": "#666"}),
                    html.Span(f"{f.get('label')}: ",
                              style={"color": "#222"}),
                    html.Span(
                        _fmt_pct(fscore),
                        style={"color": fcolor, "fontWeight": 600,
                               "fontVariantNumeric": "tabular-nums"},
                    ),
                    html.Span(f"  (weight {int(f.get('weight', 0) * 100)}%)",
                              style={"color": "#666", "fontSize": "11px"}),
                    html.Div(f.get("raw") or "",
                              style={"color": "#444", "fontSize": "11px",
                                     "marginLeft": "16px"}),
                ],
                style={"fontSize": "12px", "marginTop": "2px"},
            ))
    return html.Div(rows, style={"marginBottom": "8px"})


def _render_scores(retention: Optional[float],
                    viability: Optional[float],
                    retention_breakdown_data: Optional[dict] = None,
                    viability_breakdown_data: Optional[dict] = None) -> Any:
    """score readout with per-factor detail."""
    return html.Div(
        [
            _render_score_block("Retention",
                                 retention, retention_breakdown_data),
            _render_score_block("Viability",
                                 viability, viability_breakdown_data),
        ],
        style={"marginBottom": "6px"},
    )


def _render_polygon_detail(
    chosen_payload: Optional[dict],
    overlap: Optional[list[dict]] = None,
    store: Optional[dict] = None,
    h3_id: Optional[str] = None,
    retention: Optional[float] = None,
    viability: Optional[float] = None,
    retention_breakdown_data: Optional[dict] = None,
    viability_breakdown_data: Optional[dict] = None,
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
    if (retention is not None or viability is not None
            or retention_breakdown_data or viability_breakdown_data):
        sections.append(_render_scores(
            retention, viability,
            retention_breakdown_data, viability_breakdown_data,
        ))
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
    Input("hex-store", "data"),
    State("hex-data", "clickData"),
    State("hex-water", "clickData"),
    State("hex-nodata", "clickData"),
    State("grid-store", "data"),
    State("hex-selected", "data"),
    prevent_initial_call=True,
)
def _on_hex_click(n_data, n_water, n_nodata, hex_store,
                   click_data, click_water, click_nodata,
                   grid_store, hex_selected):
    ctx = dash.callback_context
    if not ctx.triggered:
        return no_update, no_update
    triggered = ctx.triggered[0]["prop_id"].split(".")[0]

    if triggered == "hex-store":
        sel_features = (hex_selected or {}).get("features") or []
        if not sel_features or not hex_store:
            return no_update, no_update
        sel_h3 = sel_features[0].get("properties", {}).get("h3")
        info = hex_store.get(sel_h3) if sel_h3 else None
        if not info:
            return no_update, no_update
        mukey = info.get("mukey")
        payload = (grid_store or {}).get(str(mukey)) if mukey else None
        return (_render_polygon_detail(
            payload, info.get("overlap"), grid_store, sel_h3,
            info.get("retention"), info.get("viability"),
            info.get("retention_breakdown"),
            info.get("viability_breakdown"),
        ), no_update)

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
    retention = props.get("retention")
    viability = props.get("viability")
    retention_bd = props.get("retention_breakdown")
    viability_bd = props.get("viability_breakdown")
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
    payload = (grid_store or {}).get(str(mukey)) if mukey else None
    return (_render_polygon_detail(payload, overlap, grid_store, h3_id,
                                     retention, viability,
                                     retention_bd, viability_bd),
            highlight_fc)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8050, debug=False)
