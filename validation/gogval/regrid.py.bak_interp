"""
Putting observations and model on a common grid.

Direction of the interpolation
------------------------------
Observations are interpolated **onto the model grid**, not the other way
round.  Two reasons:

1. Every gridded product used here is an L4 *analysis* - already smooth and
   gap-free, produced by optimal interpolation of sparser measurements.
   Interpolating a smooth field onto a finer grid invents no structure; it
   simply evaluates the analysis where the model has points.
2. The land/sea mask, the bathymetry and the dynamic regions are all defined
   on the model grid.  Keeping that grid as the common one means the regional
   averages are computed over exactly the cells the regions were defined on.

The cost is that model-observation differences include the model's own
sub-analysis-scale variance, which the observation product cannot see.  That
is a real limitation and it inflates RMSE, particularly against the coarse
DUACS maps.  :func:`match_effective_resolution` exists to quantify it: it
smooths the model to the product's effective resolution and the notebook
reports the scores both ways.

Method
------
``xesmf`` bilinear interpolation, with ``extrap_method=None``: points outside
the observation's valid data (land in the product's own mask, or outside its
domain) become NaN rather than being filled from far away.  Weights are
computed once per product and reused for every time step.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import xarray as xr

try:
    import xesmf as xe
except ImportError:  # pragma: no cover
    xe = None


def model_target(grid: xr.Dataset) -> xr.Dataset:
    """The ROMS rho grid in the form ``xesmf`` expects (``lon``/``lat``)."""
    return xr.Dataset(
        {
            "lon": (("eta_rho", "xi_rho"), grid["lon_rho"].values),
            "lat": (("eta_rho", "xi_rho"), grid["lat_rho"].values),
        }
    )


def _as_lonlat(ds: xr.Dataset | xr.DataArray) -> xr.Dataset:
    """Rename whatever the product calls its coordinates to ``lon``/``lat``."""
    ren = {}
    for cand, want in (("longitude", "lon"), ("latitude", "lat"),
                       ("LONGITUDE", "lon"), ("LATITUDE", "lat")):
        if cand in ds.coords or cand in ds.dims:
            ren[cand] = want
    return ds.rename(ren) if ren else ds


def make_regridder(obs: xr.Dataset, grid: xr.Dataset, method: str = "bilinear",
                   weights_file: Path | None = None):
    """Build (or reuse) the obs -> model-grid regridder.

    ``weights_file`` caches the sparse weight matrix.  Computing weights for a
    0.01 degree product such as MUR takes far longer than applying them, so
    caching matters when the notebook is re-run.
    """
    if xe is None:
        raise ImportError("xesmf is required for regridding")
    src = _as_lonlat(obs)
    dst = model_target(grid)
    kwargs = dict(method=method, periodic=False, extrap_method=None, ignore_degenerate=True)
    if weights_file is not None and Path(weights_file).exists():
        return xe.Regridder(src, dst, filename=str(weights_file), reuse_weights=True, **kwargs)
    rg = xe.Regridder(src, dst, **kwargs)
    if weights_file is not None:
        Path(weights_file).parent.mkdir(parents=True, exist_ok=True)
        rg.to_netcdf(str(weights_file))
    return rg


def to_model_grid(obs: xr.DataArray, grid: xr.Dataset, regridder=None,
                  weights_file: Path | None = None) -> xr.DataArray:
    """Interpolate one observation field onto the model rho grid.

    NaNs in the source (clouds, land, outside the swath) propagate: a model
    cell whose surrounding observation cells are not all valid becomes NaN
    rather than being filled by extrapolation.
    """
    src = _as_lonlat(obs)
    if regridder is None:
        regridder = make_regridder(src.to_dataset(name=src.name or "var"), grid,
                                   weights_file=weights_file)
    out = regridder(src, keep_attrs=True)
    out = out.assign_coords(lon_rho=grid["lon_rho"], lat_rho=grid["lat_rho"])
    return out


# --------------------------------------------------------------------------
# Effective resolution
# --------------------------------------------------------------------------


def match_effective_resolution(field: xr.DataArray, grid: xr.Dataset,
                               target_km: float) -> xr.DataArray:
    """Smooth a model field to roughly the effective resolution of a product.

    A boxcar average over a window of ``target_km``, applied in grid-index
    space.  The ROMS grid here is close to uniform at about 4 km, so a window
    of ``target_km / 4`` cells is a fair approximation; the exact spacing is
    taken from ``pm`` so the window adapts if the grid is stretched.

    This is deliberately crude.  Its purpose is to show whether an RMSE is
    dominated by scales the observation cannot resolve, not to be a careful
    spectral filter.
    """
    dx_km = float((1.0 / grid["pm"]).mean()) / 1000.0
    w = max(int(round(target_km / dx_km)), 1)
    if w <= 1:
        return field
    # ``min_periods`` keeps coastal cells rather than eroding the coastline
    # by half a window on every side.
    return (
        field.rolling(eta_rho=w, xi_rho=w, center=True, min_periods=max(w * w // 4, 1))
        .mean()
        .where(field.notnull())
    )


# --------------------------------------------------------------------------
# Point extraction, for along-track and profile matchups
# --------------------------------------------------------------------------


def nearest_grid_index(grid: xr.Dataset, lon, lat, wet_only: bool = True):
    """Index of the nearest wet rho point to each (lon, lat).

    Uses a flat equirectangular approximation, which is accurate to much
    better than a grid cell over a domain this size, and returns the
    separation so the notebook can reject matchups that fall too far away.
    """
    lon = np.atleast_1d(np.asarray(lon, dtype="float64"))
    lat = np.atleast_1d(np.asarray(lat, dtype="float64"))

    glon = grid["lon_rho"].values
    glat = grid["lat_rho"].values
    if wet_only and "mask_rho" in grid:
        wet = np.asarray(grid["mask_rho"].values, dtype=bool)
    else:
        wet = np.ones_like(glon, dtype=bool)

    jj = np.full(lon.shape, -1, dtype=int)
    ii = np.full(lon.shape, -1, dtype=int)
    sep = np.full(lon.shape, np.nan)

    cos0 = np.cos(np.radians(np.nanmean(glat)))
    gl = glon.ravel()
    ga = glat.ravel()
    wv = wet.ravel()
    gl_w, ga_w = gl[wv], ga[wv]
    idx_w = np.nonzero(wv)[0]

    for k, (lo, la) in enumerate(zip(lon, lat)):
        d2 = ((gl_w - lo) * cos0) ** 2 + (ga_w - la) ** 2
        p = int(np.argmin(d2))
        flat = idx_w[p]
        j, i = np.unravel_index(flat, glon.shape)
        jj[k], ii[k] = j, i
        sep[k] = np.sqrt(d2[p]) * 111.195  # degrees -> km
    return jj, ii, sep
