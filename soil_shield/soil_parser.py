from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from config import NO_DATA_COMPONENTS, NO_DATA_THRESHOLD_PCT


@dataclass
class Horizon:
    name: Optional[str]
    top_cm: Optional[float]
    bottom_cm: Optional[float]
    om_pct: Optional[float]
    ph: Optional[float]
    sand_pct: Optional[float]
    clay_pct: Optional[float]


@dataclass
class Component:
    cokey: str
    name: Optional[str]
    pct: Optional[float]
    is_major: bool
    drainage_class: Optional[str]
    taxonomic_order: Optional[str]
    taxonomic_suborder: Optional[str]
    horizons: list[Horizon] = field(default_factory=list)


@dataclass
class SoilPolygon:
    mukey: str
    map_unit_name: Optional[str]
    survey_area: Optional[str]
    area_symbol: Optional[str]
    total_acres: Optional[float]
    components: list[Component] = field(default_factory=list)
    has_data: bool = False


def _to_float(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _is_no_data_name(compname: Optional[str]) -> bool:
    if not compname:
        return True
    n = compname.lower()
    return any(token in n for token in NO_DATA_COMPONENTS)


def _is_major(flag) -> bool:
    if flag is None:
        return False
    return str(flag).strip().lower() in {"yes", "y", "true", "1"}


def _any_horizon_data(comp: Component) -> bool:
    for h in comp.horizons:
        if any(v is not None for v in (h.om_pct, h.ph, h.sand_pct, h.clay_pct)):
            return True
    return False


def _compute_has_data(components: list[Component]) -> bool:
    """true when no-data components are under the threshold and at least one
    major component has any surface horizon property."""
    if not components:
        return False
    total_pct = sum((c.pct or 0) for c in components) or 1.0
    no_data_pct = sum(
        (c.pct or 0) for c in components if _is_no_data_name(c.name)
    )
    if (no_data_pct / total_pct) * 100.0 >= NO_DATA_THRESHOLD_PCT:
        return False
    for c in components:
        if c.is_major and _any_horizon_data(c):
            return True
    return any(_any_horizon_data(c) for c in components)


def parse_ssurgo_rows(rows: list[dict]) -> dict[str, SoilPolygon]:
    """group raw sda rows into a {mukey: SoilPolygon} dict."""
    polys: dict[str, SoilPolygon] = {}
    comp_index: dict[tuple[str, str], Component] = {}
    horizon_seen: set[tuple] = set()

    for r in rows:
        mukey = str(r.get("mukey")) if r.get("mukey") is not None else None
        if not mukey:
            continue
        poly = polys.get(mukey)
        if poly is None:
            poly = SoilPolygon(
                mukey=mukey,
                map_unit_name=r.get("muname"),
                survey_area=r.get("areaname"),
                area_symbol=r.get("areasymbol"),
                total_acres=_to_float(r.get("muacres")),
            )
            polys[mukey] = poly

        cokey = r.get("cokey")
        if cokey is None:
            continue
        cokey = str(cokey)
        comp = comp_index.get((mukey, cokey))
        if comp is None:
            comp = Component(
                cokey=cokey,
                name=r.get("compname"),
                pct=_to_float(r.get("comppct_r")),
                is_major=_is_major(r.get("majcompflag")),
                drainage_class=r.get("drainagecl"),
                taxonomic_order=r.get("taxorder"),
                taxonomic_suborder=r.get("taxsuborder"),
            )
            comp_index[(mukey, cokey)] = comp
            poly.components.append(comp)

        hzname = r.get("hzname")
        top = _to_float(r.get("hzdept_r"))
        bottom = _to_float(r.get("hzdepb_r"))
        if hzname is None and top is None and bottom is None:
            continue
        key = (cokey, hzname, top, bottom)
        if key in horizon_seen:
            continue
        horizon_seen.add(key)
        comp.horizons.append(Horizon(
            name=hzname,
            top_cm=top,
            bottom_cm=bottom,
            om_pct=_to_float(r.get("om_r")),
            ph=_to_float(r.get("ph1to1h2o_r")),
            sand_pct=_to_float(r.get("sandtotal_r")),
            clay_pct=_to_float(r.get("claytotal_r")),
        ))

    for poly in polys.values():
        poly.components.sort(key=lambda c: (c.pct or 0), reverse=True)
        poly.has_data = _compute_has_data(poly.components)

    return polys
