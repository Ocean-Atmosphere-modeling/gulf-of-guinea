"""
Loading the ROMS run.

The three output streams serve different purposes here:

``avg_``  daily *averages* of the full 3-D state.  These are what the daily
          L4 satellite analyses should be compared against: comparing a daily
          analysis with an instantaneous model snapshot would attribute the
          model's own sub-daily variability (including the tide) to model
          error.

``his_``  daily *snapshots* of the full 3-D state.  Used for profile
          matchups, where the observation is itself an instantaneous cast.

``qck_``  3-hourly surface fields (``zeta``, ``ubar``, ``vbar``, ``shflux``).
          The only stream fast enough for harmonic analysis of the tide.

Every loader is lazy: files are opened with ``xr.open_mfdataset`` and nothing
is read until a reduction is computed.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import config


# --------------------------------------------------------------------------
# Opening the output streams
# --------------------------------------------------------------------------


def open_stream(kind: str, run: config.Run | None = None, chunks: dict | None = None) -> xr.Dataset:
    """Open one output stream of ``run`` as a single lazy dataset.

    Parameters
    ----------
    kind
        ``"avg"``, ``"his"`` or ``"qck"``.
    chunks
        Dask chunking.  The default chunks one file per time block, which is
        how the data is laid out on disk and therefore the cheapest to read.

    Notes
    -----
    ``decode_timedelta=False`` is set explicitly: several ROMS scalars carry
    a ``units`` of ``"second"``, which newer xarray would otherwise decode to
    timedeltas and warn about.
    """
    run = run or config.RUN
    files = run.files(kind)
    if not files:
        raise FileNotFoundError(f"no {kind}_ files in {run.folder}")
    ds = xr.open_mfdataset(
        files,
        combine="nested",
        concat_dim="ocean_time",
        chunks=chunks if chunks is not None else {"ocean_time": 1},
        decode_timedelta=False,
        parallel=False,
        data_vars="minimal",
        coords="minimal",
        compat="override",
    )
    return ds


def run_window(run: config.Run | None = None) -> tuple[pd.Timestamp, pd.Timestamp, int]:
    """Read the *actual* time span of the run from the ``avg_`` files.

    Returns ``(first_time, last_time, n_records)``.  The notebook checks this
    against the nominal window in :data:`gogval.config.RUN` rather than
    trusting the folder name.
    """
    run = run or config.RUN
    ds = open_stream("avg", run)
    t = pd.to_datetime(ds.ocean_time.values)
    return t[0], t[-1], t.size


# --------------------------------------------------------------------------
# Static grid
# --------------------------------------------------------------------------


def grid(run: config.Run | None = None) -> xr.Dataset:
    """The static grid: coordinates, bathymetry and land/sea mask.

    Read from the first ``avg_`` file rather than the grid file, so that what
    is used here is exactly what the model used, including any land mask
    edits applied at run time.
    """
    run = run or config.RUN
    f = run.files("avg")[0]
    ds = xr.open_dataset(f, decode_timedelta=False)
    keep = [v for v in ("lon_rho", "lat_rho", "h", "mask_rho", "pm", "pn", "angle", "f") if v in ds]
    g = ds[keep].load()
    ds.close()
    # Cell area, needed for area-weighted regional averages.  pm and pn are
    # the inverse grid spacings in xi and eta, so 1/(pm*pn) is the cell area.
    if "pm" in g and "pn" in g:
        g["area"] = 1.0 / (g["pm"] * g["pn"])
        g["area"].attrs.update(units="m2", long_name="cell area")
    g["mask_rho"] = g["mask_rho"].astype(bool)
    return g


# --------------------------------------------------------------------------
# Surface fields
# --------------------------------------------------------------------------


def surface_daily(run: config.Run | None = None) -> xr.Dataset:
    """Daily-mean surface temperature, salinity and sea level from ``avg_``.

    The surface is the *last* s-level (``s_rho = -1``); ROMS orders s_rho from
    the bed upward, so ``isel(s_rho=-1)`` is the top model layer, about half a
    layer thickness below the free surface.

    Returns a dataset with ``sst``, ``sss`` and ``zeta`` on the rho grid,
    land masked to NaN, and ``ocean_time`` renamed to ``time``.
    """
    run = run or config.RUN
    ds = open_stream("avg", run)
    g = grid(run)

    out = xr.Dataset(
        {
            "sst": ds["temp"].isel(s_rho=-1, drop=True),
            "sss": ds["salt"].isel(s_rho=-1, drop=True),
            "zeta": ds["zeta"],
        }
    )
    out = out.rename({"ocean_time": "time"})
    out = out.assign_coords(lon_rho=g.lon_rho, lat_rho=g.lat_rho)
    out = out.where(g.mask_rho)

    out["sst"].attrs.update(units="degC", long_name="daily-mean surface layer temperature")
    out["sss"].attrs.update(units="1e-3", long_name="daily-mean surface layer salinity")
    out["zeta"].attrs.update(units="m", long_name="daily-mean free-surface height")
    out.attrs["source"] = str(run.folder)
    out.attrs["stream"] = "avg (daily means)"
    return out


def zeta_3hourly(run: config.Run | None = None) -> xr.DataArray:
    """3-hourly free-surface height from ``qck_``, for harmonic analysis.

    Returns a DataArray with dims ``(time, eta_rho, xi_rho)``, land set to NaN.
    """
    run = run or config.RUN
    ds = open_stream("qck", run)
    g = grid(run)
    z = ds["zeta"].rename({"ocean_time": "time"})
    z = z.assign_coords(lon_rho=g.lon_rho, lat_rho=g.lat_rho)
    z = z.where(g.mask_rho)
    z.attrs.update(units="m", long_name="free-surface height, 3-hourly instantaneous")
    return z


# --------------------------------------------------------------------------
# Profiles
# --------------------------------------------------------------------------


def z_rho(ds: xr.Dataset, g: xr.Dataset, zeta: xr.DataArray | None = None) -> xr.DataArray:
    """Depth of each rho-point, in metres, negative downward.

    Implements the ROMS vertical stretching ``Vtransform = 2``
    (``ocean_s_coordinate_g2``), which is what the attributes on ``s_rho``
    declare::

        S  = (hc * s + h * C) / (hc + h)
        z  = zeta + (zeta + h) * S

    ``hc``, ``s_rho`` and ``Cs_r`` are read from the file, so this follows
    whatever stretching the run actually used.
    """
    hc = float(ds["hc"].values) if "hc" in ds else float(ds["Tcline"].values)
    s = ds["s_rho"]
    C = ds["Cs_r"]
    h = g["h"]
    if zeta is None:
        zeta = xr.zeros_like(h)
    S = (hc * s + h * C) / (hc + h)
    z = zeta + (zeta + h) * S
    z.name = "z_rho"
    z.attrs.update(units="m", positive="up", long_name="depth of rho points")
    return z


def profile_at(
    ds: xr.Dataset,
    g: xr.Dataset,
    lon: float,
    lat: float,
    time: pd.Timestamp,
    variables: tuple[str, ...] = ("temp", "salt"),
) -> xr.Dataset:
    """Nearest-neighbour model profile at one location and time.

    Nearest neighbour, not interpolation: the model grid is ~4 km while the
    position uncertainty of a drifting float over the matchup window is of
    the same order, so interpolating would imply a precision the matchup does
    not have.  The index chosen and the resulting separation are returned as
    coordinates so the notebook can report them.
    """
    d2 = (g.lon_rho - lon) ** 2 + (g.lat_rho - lat) ** 2
    d2 = d2.where(g.mask_rho)
    flat = int(d2.argmin().values)
    jj, ii = np.unravel_index(flat, d2.shape)

    sel = ds.isel(eta_rho=jj, xi_rho=ii)
    sel = sel.sel(ocean_time=time, method="nearest")

    gg = g.isel(eta_rho=jj, xi_rho=ii)
    zz = z_rho(sel, gg, zeta=sel["zeta"] if "zeta" in sel else None)

    out = xr.Dataset({v: sel[v] for v in variables if v in sel})
    out = out.assign_coords(
        z=zz,
        model_lon=float(gg.lon_rho),
        model_lat=float(gg.lat_rho),
        model_time=sel.ocean_time,
        obs_lon=lon,
        obs_lat=lat,
        eta_rho=jj,
        xi_rho=ii,
    )
    # Great-circle separation between the requested point and the grid cell used.
    r = 6371.0
    dlon = np.radians(float(gg.lon_rho) - lon)
    dlat = np.radians(float(gg.lat_rho) - lat)
    a = np.sin(dlat / 2) ** 2 + np.cos(np.radians(lat)) * np.cos(np.radians(float(gg.lat_rho))) * np.sin(dlon / 2) ** 2
    out = out.assign_coords(separation_km=2 * r * np.arcsin(np.sqrt(a)))
    return out
