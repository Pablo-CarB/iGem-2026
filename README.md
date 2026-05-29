# SOIL Shield (data layer)

A Dash web app that overlays an H3 resolution-10 hex grid on a Leaflet map
and spatially joins each hex to its containing USDA SSURGO polygon.  
Built for the Northeastern iGEM 2026 project to scope where engineered
bacteria could be deployed for naphthalene bioremediation.

## What it currently does

- Accepts a US lat/lon plus a radius (≤ 2 mi).
- Queries SSURGO via the USDA Soil Data Access REST API.
- Builds an H3 res-10 grid (~3.5 acres per hex) over the radius.
- Spatially joins each hex's center to its SSURGO polygon.
- Renders has-data hexes in neutral blue; no-data hexes (urban / water /
  rock outcrop / null props) grayed out.
- Click a hex -> side panel with components (with % composition, drainage
  class, taxonomy) and surface horizon (0–5 cm) properties (OM%, pH,
  sand%, clay%).


