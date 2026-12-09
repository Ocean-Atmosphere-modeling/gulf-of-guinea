"""
Dynamic regions for spatial averaging.

Averaging a skill score over the whole domain mixes regimes that fail in
different ways: a shelf cell dominated by river water, an upwelling cell on
the equator and a quiet open-ocean cell all contribute equally to a domain
mean, and a good score in one can hide a bad score in another.  The regions
below split the domain along the physical boundaries that matter in the Gulf
of Guinea, so each score describes one regime.

Regions overlap by design (``equatorial`` crosses ``open_ocean``); each is an
independent mask, not a partition.

References for the boundaries used
----------------------------------
* The 200 m isobath is the conventional shelf break and separates
  tidally- and river-influenced water from the open ocean.
* The equatorial band (2 S - 2 N) contains the Equatorial Undercurrent and
  the cold tongue, whose seasonal development is the main test of a Gulf of
  Guinea hindcast.
* The Guinea Current flows eastward along the north coast between about
  3 N and 6 N.
* The Angola-Benguela front sits near 15-17 S in the annual mean; only its
  northern approach lies inside this domain, south of about 8 S.
* The Niger and Congo plumes are the two freshwater sources that dominate
  surface salinity, and are the regions where an SSS error is expected.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import xarray as xr


@dataclass(frozen=True)
class Region:
    key: str
    label: str
    rationale: str
    #: Called with (lon, lat, h) DataArrays, returns a boolean DataArray.
    test: Callable[[xr.DataArray, xr.DataArray, xr.DataArray], xr.DataArray]


#: Depth, in metres, taken as the shelf break.
SHELF_BREAK_M = 200.0


REGIONS: tuple[Region, ...] = (
    Region(
        "domain",
        "Whole domain",
        "All wet points.  Reported for completeness, but regional scores are the informative ones.",
        lambda lon, lat, h: xr.ones_like(h, dtype=bool),
    ),
    Region(
        "shelf",
        "Shelf (h < 200 m)",
        "Tides, river water and the bottom boundary layer all matter here, and the "
        "model's bathymetry and vertical mixing are least constrained.",
        lambda lon, lat, h: h < SHELF_BREAK_M,
    ),
    Region(
        "open_ocean",
        "Open ocean (h > 1000 m)",
        "Away from the shelf and the plumes, where the surface fields should be "
        "set by air-sea fluxes and the large-scale circulation alone.",
        lambda lon, lat, h: h > 1000.0,
    ),
    Region(
        "equatorial",
        "Equatorial band (2 S - 2 N)",
        "The cold tongue and the Equatorial Undercurrent.  The seasonal cooling here "
        "is the single most demanding SST test in this domain.",
        lambda lon, lat, h: (lat >= -2.0) & (lat <= 2.0) & (h > SHELF_BREAK_M),
    ),
    Region(
        "guinea_current",
        "Guinea Current (3 N - 6 N, 8 W - 4 E)",
        "The eastward coastal jet along the north coast, with its seasonal coastal "
        "upwelling off Ghana and Cote d'Ivoire.",
        lambda lon, lat, h: (lat >= 3.0) & (lat <= 6.0) & (lon >= -8.0) & (lon <= 4.0),
    ),
    Region(
        "angola",
        "Angola sector (south of 6 S, east of 8 E)",
        "The southern limb: the Angola Current and the northern approach to the "
        "Angola-Benguela front, where the model is closest to its open boundary.",
        lambda lon, lat, h: (lat <= -6.0) & (lon >= 8.0),
    ),
    Region(
        "niger_plume",
        "Niger plume (3 N - 6 N, 3 E - 9 E)",
        "The Niger delta outflow.  Surface salinity here is set by river discharge, "
        "which the model takes from GloFAS, so an SSS error here is a forcing error "
        "as much as an ocean error.",
        lambda lon, lat, h: (lat >= 3.0) & (lat <= 6.0) & (lon >= 3.0) & (lon <= 9.0),
    ),
    Region(
        "congo_plume",
        "Congo plume (8 S - 4 S, 8 E - 13 E)",
        "The Congo outflow, the largest freshwater source in the domain and a "
        "near-permanent low-salinity surface lens.",
        lambda lon, lat, h: (lat >= -8.0) & (lat <= -4.0) & (lon >= 8.0) & (lon <= 13.0),
    ),
)

REGION_BY_KEY = {r.key: r for r in REGIONS}


def masks(
    lon: xr.DataArray,
    lat: xr.DataArray,
    h: xr.DataArray,
    wet: xr.DataArray | None = None,
) -> xr.Dataset:
    """Boolean mask for every region, on whatever grid ``lon``/``lat``/``h`` share.

    Parameters
    ----------
    lon, lat, h
        Longitude, latitude and depth on a common grid.  ``h`` may be the ROMS
        bathymetry on the model grid, or a regridded copy of it on an
        observation grid.
    wet
        Optional land/sea mask; every region is intersected with it so that
        land never enters an average.

    Returns
    -------
    xr.Dataset
        One boolean variable per region key, each carrying ``label`` and
        ``rationale`` attributes.
    """
    out = {}
    for r in REGIONS:
        m = r.test(lon, lat, h)
        if wet is not None:
            m = m & wet
        m = m.rename(r.key)
        m.attrs.update(label=r.label, rationale=r.rationale)
        out[r.key] = m
    return xr.Dataset(out)


def counts(region_masks: xr.Dataset) -> dict[str, int]:
    """Number of grid cells in each region, so sample size is always visible."""
    return {k: int(region_masks[k].sum()) for k in region_masks.data_vars}
