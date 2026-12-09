"""
Putting observations and model on a common grid.

The rule: compare on the coarser grid, by averaging
-----------------------------------------------------
Whichever of the two fields is finer is **area-averaged onto the coarser
grid**, and the scores are computed there.  No field is ever interpolated
onto a grid finer than its own.

This matters because the two operations answer different questions.
Interpolating a coarse analysis onto the 4 km model grid evaluates the
analysis at points it never resolved, and the resulting difference contains
all of the model's sub-analysis-scale variance -- structure the observation
could not have seen, charged to the model as error.  Averaging the model
down to the observation's footprint instead compares like with like: the
observation reports a spatial average over its cell, and so now does the
model.

In this configuration that means the model is averaged onto the observation
grid for almost every product -- OSTIA at 0.05 deg, REMSS at 0.09 deg,
MULTIOBS and DUACS at 0.125 deg, SMAP at 0.25 deg are all coarser than the
4 km model.  MUR is the exception at 0.01 deg: it is finer than the model,
so MUR is averaged onto the model grid.  :func:`plan` decides the direction
from the grids themselves rather than from a hard-coded list.

Grid spacing is not the same as effective resolution
----------------------------------------------------
Averaging onto the observation's *grid* does not undo the smoothing already
inside the observation's *analysis*.  DUACS maps are delivered on a 0.125 deg
(~14 km) grid but their optimal interpolation damps everything below roughly
100-150 km.  So even after conservative averaging the model retains variance
the altimeter map cannot represent, and
:func:`match_effective_resolution` is still the way to test how much that
matters.  The notebook reports both.

Method
------
``xesmf`` first-order conservative remapping, which is exactly an
area-weighted average of the source cells overlapping each target cell.  It
needs cell *corners*, not just centres: :func:`rho_corners` builds them for
the curvilinear ROMS grid and :func:`latlon_corners` for a regular product
grid.

Missing data is handled with ``skipna=True`` and a coverage threshold, so a
target cell on the coast is averaged from the valid source cells that fall
inside it, and is set to NaN once too much of it is land.  Weights are
computed once per product and cached on disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xarray as xr

try:
    import xesmf as xe
except ImportError:  # pragma: no cover
    xe = None


#: Fraction of a target cell that may be missing before the average is
#: discarded.  0.5 keeps a coastal cell that is half ocean and rejects one
#: that is mostly land, which is the behaviour you want when a 0.125 deg
#: observation cell straddles a coastline.
NA_THRESHOLD = 0.5


def model_target(grid: xr.Dataset) -> xr.Dataset:
    """The ROMS rho grid in the form ``xesmf`` expects (``lon``/``lat``)."""
    return xr.Dataset(
        {
            "lon": (("eta_rho", "xi_rho"), grid["lon_rho"].values),
            "lat": (("eta_rho", "xi_rho"), grid["lat_rho"].values),
        }
    )


# --------------------------------------------------------------------------
# Cell corners
# --------------------------------------------------------------------------


def _pad_extrapolate(a: np.ndarray) -> np.ndarray:
    """Grow a centre array by one cell on each side, by linear extrapolation."""
    ny, nx = a.shape
    b = np.empty((ny + 2, nx + 2), dtype="float64")
    b[1:-1, 1:-1] = a
    b[0, 1:-1] = 2 * a[0, :] - a[1, :]
    b[-1, 1:-1] = 2 * a[-1, :] - a[-2, :]
    b[:, 0] = 2 * b[:, 1] - b[:, 2]
    b[:, -1] = 2 * b[:, -2] - b[:, -3]
    return b


def _corners_from_centers(a: np.ndarray) -> np.ndarray:
    """``(ny, nx)`` cell centres -> ``(ny+1, nx+1)`` cell corners.

    Each interior corner is the mean of the four centres around it, which is
    the psi point of a ROMS grid; the outer ring is extrapolated.  Exact for
    a uniform grid and accurate to the curvature otherwise.
    """
    e = _pad_extrapolate(np.asarray(a, dtype="float64"))
    return 0.25 * (e[:-1, :-1] + e[1:, :-1] + e[:-1, 1:] + e[1:, 1:])


def rho_corners(grid: xr.Dataset) -> tuple[np.ndarray, np.ndarray]:
    """Corner longitudes and latitudes of the ROMS rho cells."""
    return (_corners_from_centers(grid["lon_rho"].values),
            _corners_from_centers(grid["lat_rho"].values))


def latlon_corners(lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Edges of a regular 1-D lon/lat grid: ``n`` centres -> ``n+1`` edges."""
    def _edges(c):
        c = np.asarray(c, dtype="float64")
        mid = 0.5 * (c[:-1] + c[1:])
        return np.concatenate([[c[0] - (mid[0] - c[0])], mid,
                               [c[-1] + (c[-1] - mid[-1])]])
    return _edges(lon), _edges(lat)


def cell_area(lon_b: np.ndarray, lat_b: np.ndarray) -> np.ndarray:
    """Area of each cell of a regular lon/lat grid, in square metres.

    Uses the exact spherical-band formula, so cells are not assumed equal
    in area with latitude.  Needed for the area-weighted regional means.
    """
    R = 6_371_000.0
    dlon = np.radians(np.diff(lon_b))
    sin_lat = np.sin(np.radians(lat_b))
    dband = np.abs(np.diff(sin_lat))
    return R**2 * np.outer(dband, dlon)


def mean_cell_km(lon: np.ndarray, lat: np.ndarray) -> float:
    """Representative cell size, in kilometres, for comparing two grids."""
    lon = np.asarray(lon, dtype="float64")
    lat = np.asarray(lat, dtype="float64")
    if lon.ndim == 1:
        dx = np.abs(np.diff(lon)).mean() * 111.195 * np.cos(np.radians(np.nanmean(lat)))
        dy = np.abs(np.diff(lat)).mean() * 111.195
    else:
        dx = np.abs(np.diff(lon, axis=1)).mean() * 111.195 * np.cos(np.radians(np.nanmean(lat)))
        dy = np.abs(np.diff(lat, axis=0)).mean() * 111.195
    return float(np.sqrt(dx * dy))


def _as_lonlat(ds: xr.Dataset | xr.DataArray) -> xr.Dataset:
    """Rename whatever the product calls its coordinates to ``lon``/``lat``."""
    ren = {}
    for cand, want in (("longitude", "lon"), ("latitude", "lat"),
                       ("LONGITUDE", "lon"), ("LATITUDE", "lat")):
        if cand in ds.coords or cand in ds.dims:
            ren[cand] = want
    return ds.rename(ren) if ren else ds


@dataclass
class Plan:
    """How one product and the model are brought onto a common grid.

    ``target`` is ``"obs"`` when the model is averaged down to the product's
    grid (the usual case) and ``"model"`` when the product is finer and is
    averaged onto the model grid instead.

    ``regrid_model`` and ``regrid_obs`` each put their field on the target
    grid; one of them is the identity.
    """

    target: str
    cell_km_model: float
    cell_km_obs: float
    lon: xr.DataArray
    lat: xr.DataArray
    area: xr.DataArray
    h: xr.DataArray
    wet: xr.DataArray
    dims: tuple[str, str]
    _rg: object = None

    @property
    def description(self) -> str:
        if self.target == "obs":
            return (f"model ({self.cell_km_model:.1f} km) averaged onto the "
                    f"observation grid ({self.cell_km_obs:.1f} km)")
        return (f"observation ({self.cell_km_obs:.1f} km) averaged onto the "
                f"model grid ({self.cell_km_model:.1f} km)")

    def regrid_model(self, da: xr.DataArray) -> xr.DataArray:
        if self.target == "model":
            return da
        return _apply(self._rg, da, self.lon, self.lat, self.dims)

    def regrid_obs(self, da: xr.DataArray) -> xr.DataArray:
        if self.target == "obs":
            return da.rename({d: t for d, t in zip(_latlon_dims(da), self.dims)}) \
                if _latlon_dims(da) != self.dims else da
        return _apply(self._rg, _as_lonlat(da), self.lon, self.lat, self.dims)


def _latlon_dims(da) -> tuple[str, ...]:
    return tuple(d for d in da.dims if d not in ("time",))


def _apply(rg, da, lon, lat, dims):
    """Run a regridder and attach the target coordinates."""
    out = rg(_as_lonlat(da), keep_attrs=True, skipna=True, na_thres=NA_THRESHOLD)
    ren = {d: t for d, t in zip(_latlon_dims(out), dims) if d != t}
    if ren:
        out = out.rename(ren)
    return out.assign_coords({lon.name: lon, lat.name: lat})


def plan(grid: xr.Dataset, obs: xr.Dataset | xr.DataArray,
         weights_dir: Path | None = None, key: str = "product",
         verbose: bool = True) -> Plan:
    """Decide which way to average, and build the machinery to do it.

    The finer grid is always the one that gets averaged.  Everything the
    scoring needs on the target grid - coordinates, cell areas, bathymetry
    and a wet mask - is built here too, so the regional means are computed
    over cells that actually exist on that grid.
    """
    if xe is None:
        raise ImportError("xesmf is required for regridding")

    src = _as_lonlat(obs if isinstance(obs, xr.Dataset) else obs.to_dataset(name="v"))
    olon = np.asarray(src["lon"].values)
    olat = np.asarray(src["lat"].values)
    km_obs = mean_cell_km(olon, olat)
    km_model = mean_cell_km(grid["lon_rho"].values, grid["lat_rho"].values)

    mlon_b, mlat_b = rho_corners(grid)
    model_ds = xr.Dataset(
        {"lon": (("eta_rho", "xi_rho"), grid["lon_rho"].values),
         "lat": (("eta_rho", "xi_rho"), grid["lat_rho"].values),
         "lon_b": (("eta_rho_b", "xi_rho_b"), mlon_b),
         "lat_b": (("eta_rho_b", "xi_rho_b"), mlat_b)}
    )
    olon_b, olat_b = latlon_corners(olon, olat)
    obs_ds = xr.Dataset(
        {"lon": ("lon", olon), "lat": ("lat", olat),
         "lon_b": ("lon_b", olon_b), "lat_b": ("lat_b", olat_b)}
    )

    wf = None
    if weights_dir is not None:
        Path(weights_dir).mkdir(parents=True, exist_ok=True)

    if km_obs >= km_model:
        # The usual case: average the model down to the product.
        target = "obs"
        wf = (Path(weights_dir) / f"cons_model_to_{key}.nc") if weights_dir else None
        rg = _build(model_ds, obs_ds, wf)
        lon2, lat2 = np.meshgrid(olon, olat)
        dims = ("lat", "lon")
        coords = {"lat": ("lat", olat), "lon": ("lon", olon)}
        lon_da = xr.DataArray(olon, dims="lon", name="lon", coords={"lon": olon})
        lat_da = xr.DataArray(olat, dims="lat", name="lat", coords={"lat": olat})
        area = xr.DataArray(cell_area(olon_b, olat_b), dims=dims, coords=coords,
                            name="area", attrs={"units": "m2"})
        # Carry the model's own bathymetry and mask onto the target grid, so
        # the dynamic regions are defined on the cells being scored.
        h_src = grid["h"].where(grid["mask_rho"])
        h = _apply(rg, h_src, lon_da, lat_da, dims)
        frac = _apply(rg, grid["mask_rho"].astype("float64"), lon_da, lat_da, dims)
        wet = (frac.fillna(0.0) >= 0.5)
    else:
        # The product is finer than the model (MUR): average it onto the model.
        target = "model"
        wf = (Path(weights_dir) / f"cons_{key}_to_model.nc") if weights_dir else None
        rg = _build(obs_ds, model_ds, wf)
        dims = ("eta_rho", "xi_rho")
        lon_da, lat_da = grid["lon_rho"], grid["lat_rho"]
        area = grid["area"] if "area" in grid else xr.ones_like(grid["h"])
        h = grid["h"].where(grid["mask_rho"])
        wet = grid["mask_rho"].astype(bool)

    p = Plan(target=target, cell_km_model=km_model, cell_km_obs=km_obs,
             lon=lon_da, lat=lat_da, area=area, h=h, wet=wet, dims=dims, _rg=rg)
    if verbose:
        print(f"  grid: {p.description}")
    return p


def _build(src: xr.Dataset, dst: xr.Dataset, weights_file: Path | None):
    """Conservative regridder, reusing cached weights when they exist."""
    kwargs = dict(method="conservative", periodic=False, ignore_degenerate=True)
    if weights_file is not None and Path(weights_file).exists():
        return xe.Regridder(src, dst, filename=str(weights_file),
                            reuse_weights=True, **kwargs)
    rg = xe.Regridder(src, dst, **kwargs)
    if weights_file is not None:
        rg.to_netcdf(str(weights_file))
    return rg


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
