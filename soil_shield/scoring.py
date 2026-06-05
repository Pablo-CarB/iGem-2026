"""rudimentary placeholder scores for naphthalene retention and kt2440
viability. each score is 0..1 or None when data is missing.

each soil property is averaged depth-weighted across horizons overlapping
the selected band, then averaged component-weighted across the polygon's
components by comppct_r. add new factors by writing a _factor_score helper
and adding it to the relevant weights dict.
"""

from __future__ import annotations

from typing import Optional

from soil_parser import Component, Horizon, SoilPolygon


_DRAINAGE_AERATION: dict[str, float] = {
    "excessively drained": 1.0,
    "somewhat excessively drained": 0.85,
    "well drained": 0.7,
    "moderately well drained": 0.5,
    "somewhat poorly drained": 0.3,
    "poorly drained": 0.15,
    "very poorly drained": 0.0,
}


DepthBand = tuple[float, float]
DEFAULT_DEPTH_BAND: DepthBand = (0.0, 5.0)


def _aeration_score(class_str: Optional[str]) -> Optional[float]:
    """0..1 measure of how aerated the soil is (1 = excessively drained)."""
    if not class_str:
        return None
    return _DRAINAGE_AERATION.get(class_str.strip().lower())


def _om_score(om_pct: Optional[float], cap_pct: float = 30.0) -> Optional[float]:
    """linear: 0% maps to 0.0, cap_pct% (or more) maps to 1.0."""
    if om_pct is None:
        return None
    return min(max(om_pct, 0.0), cap_pct) / cap_pct


def _ph_score(ph: Optional[float],
               optimum: float = 7.0,
               tolerance: float = 2.5) -> Optional[float]:
    """linear penalty from the optimum ph. zero at +/- tolerance away."""
    if ph is None:
        return None
    return max(0.0, 1.0 - abs(ph - optimum) / tolerance)


def _overlap_cm(h: Horizon, band: DepthBand) -> float:
    """cm of overlap between a horizon's depth range and the band."""
    top, bot = band
    if h.top_cm is None or h.bottom_cm is None:
        return 0.0
    lo = max(top, h.top_cm)
    hi = min(bot, h.bottom_cm)
    return max(0.0, hi - lo)


def _depth_weighted(component: Component,
                     band: DepthBand,
                     field: str) -> Optional[float]:
    """depth-weighted average of `field` across the horizons of the component
    that overlap the band. None when no overlapping horizon carries the
    field."""
    if component is None or not component.horizons:
        return None
    total_w = 0.0
    total_wv = 0.0
    for h in component.horizons:
        w = _overlap_cm(h, band)
        if w <= 0:
            continue
        v = getattr(h, field, None)
        if v is None:
            continue
        total_w += w
        total_wv += w * v
    if total_w <= 0:
        return None
    return total_wv / total_w


def _component_weighted(polygon: SoilPolygon, factor_fn) -> Optional[float]:
    """component-weighted average using comppct_r over components whose
    factor_fn returns a non-None value."""
    if polygon is None or not polygon.components:
        return None
    total_w = 0.0
    total_wv = 0.0
    n_contrib = 0
    for c in polygon.components:
        v = factor_fn(c)
        if v is None:
            continue
        w = c.pct or 0.0
        if w <= 0:
            continue
        total_w += w
        total_wv += w * v
        n_contrib += 1
    if total_w <= 0:
        return None
    return total_wv / total_w


def _weighted_avg(scores: dict[str, Optional[float]],
                   weights: dict[str, float]) -> Optional[float]:
    """weighted average of non-None scores; weights renormalize over what's
    actually available."""
    pairs = [(scores[k], weights[k]) for k in weights if scores.get(k) is not None]
    if not pairs:
        return None
    total_w = sum(w for _, w in pairs)
    if total_w <= 0:
        return None
    return sum(v * w for v, w in pairs) / total_w


RETENTION_WEIGHTS: dict[str, float] = {
    "low_aeration": 0.5,
    "om": 0.5,
}


VIABILITY_WEIGHTS: dict[str, float] = {
    "ph": 0.5,
    "aeration": 0.5,
}


def _band_label(band: DepthBand) -> str:
    return f"{band[0]:.0f}-{band[1]:.0f} cm"


def retention_breakdown(polygon: SoilPolygon,
                         band: DepthBand = DEFAULT_DEPTH_BAND) -> Optional[dict]:
    """aggregate score plus per-factor scores, weights and raw values."""
    if polygon is None or not polygon.has_data or not polygon.components:
        return None
    aeration = _component_weighted(
        polygon, lambda c: _aeration_score(c.drainage_class))
    low_aer = (1.0 - aeration) if aeration is not None else None
    om_pct = _component_weighted(
        polygon, lambda c: _depth_weighted(c, band, "om_pct"))
    om = _om_score(om_pct)
    factors = [
        {
            "key": "low_aeration",
            "label": "Low aeration",
            "score": low_aer,
            "weight": RETENTION_WEIGHTS["low_aeration"],
            "raw": (f"Aeration {aeration:.2f}, component-weighted"
                    if aeration is not None else "drainage: no data"),
        },
        {
            "key": "om",
            "label": "Organic matter",
            "score": om,
            "weight": RETENTION_WEIGHTS["om"],
            "raw": (f"OM {om_pct:.1f}% in {_band_label(band)} (cap 30%)"
                    if om_pct is not None
                    else f"OM: no data in {_band_label(band)}"),
        },
    ]
    aggregate = _weighted_avg(
        {f["key"]: f["score"] for f in factors},
        RETENTION_WEIGHTS,
    )
    return {"aggregate": aggregate, "factors": factors}


def viability_breakdown(polygon: SoilPolygon,
                         band: DepthBand = DEFAULT_DEPTH_BAND) -> Optional[dict]:
    """aggregate score plus per-factor scores, weights and raw values."""
    if polygon is None or not polygon.has_data or not polygon.components:
        return None
    aeration = _component_weighted(
        polygon, lambda c: _aeration_score(c.drainage_class))
    ph_val = _component_weighted(
        polygon, lambda c: _depth_weighted(c, band, "ph"))
    ph = _ph_score(ph_val)
    factors = [
        {
            "key": "ph",
            "label": "pH",
            "score": ph,
            "weight": VIABILITY_WEIGHTS["ph"],
            "raw": (f"pH {ph_val:.1f} in {_band_label(band)} (optimum 7.0)"
                    if ph_val is not None
                    else f"pH: no data in {_band_label(band)}"),
        },
        {
            "key": "aeration",
            "label": "Aeration",
            "score": aeration,
            "weight": VIABILITY_WEIGHTS["aeration"],
            "raw": (f"Aeration {aeration:.2f}, component-weighted"
                    if aeration is not None else "drainage: no data"),
        },
    ]
    aggregate = _weighted_avg(
        {f["key"]: f["score"] for f in factors},
        VIABILITY_WEIGHTS,
    )
    return {"aggregate": aggregate, "factors": factors}


def heatmap_color(score: Optional[float]) -> Optional[str]:
    """red (0.0) -> yellow (0.5) -> green (1.0) hex string, or None.

    used for hex fills on the map.
    """
    if score is None:
        return None
    s = max(0.0, min(1.0, score))
    if s < 0.5:
        r, g, b = 255, int(round(255 * 2 * s)), 0
    else:
        r, g, b = int(round(255 * (1 - 2 * (s - 0.5)))), 255, 0
    return f"#{r:02x}{g:02x}{b:02x}"


def heatmap_text_color(score: Optional[float]) -> Optional[str]:
    """darker red -> dark yellow/olive -> dark green, readable on white."""
    if score is None:
        return None
    s = max(0.0, min(1.0, score))
    if s < 0.5:
        r = 170
        g = int(round(140 * 2 * s))
        b = 0
    else:
        r = int(round(170 * (1 - 2 * (s - 0.5))))
        g = 130
        b = 30
    return f"#{r:02x}{g:02x}{b:02x}"
