"""
Fetching and caching the observations.

Every function here is idempotent: it writes into
:data:`gogval.config.OBS_ROOT` and returns immediately if the file is already
there.  Re-running the notebook therefore costs nothing after the first pass,
and ``force=True`` is the way to refresh a product.

Three sources, three access mechanisms:

``cmems``   ``copernicusmarine.subset`` does the spatial and temporal
            subsetting server-side, so only the requested box is transferred.
            Credentials come from ``~/.copernicusmarine``.

``podaac``  NASA distributes whole global granules (a single day of MUR is
            720 MB).  ``earthaccess`` opens them lazily over HTTP and only
            the requested byte ranges are read, so a regional subset costs a
            few MB per day instead of a gigabyte.  Credentials come from
            ``~/.netrc``.

``uhslc``   Plain HTTP download of one NetCDF file per station.
"""

from __future__ import annotations

import os
import shutil
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import config


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _done(path: Path, force: bool) -> bool:
    """True if ``path`` already holds a usable cached file."""
    if force:
        return False
    if path.is_file() and path.stat().st_size > 0:
        return True
    if path.is_dir() and any(path.iterdir()):
        return True
    return False


def cache_path(product_key: str, suffix: str = ".nc") -> Path:
    p = config.PRODUCTS[product_key]
    return config.OBS_ROOT / p.variable / f"{product_key}_{config.RUN.tag}{suffix}"


# --------------------------------------------------------------------------
# Copernicus Marine
# --------------------------------------------------------------------------


def fetch_cmems(product_key: str, force: bool = False, verbose: bool = True) -> Path:
    """Subset and cache one gridded Copernicus Marine product."""
    import copernicusmarine as cm

    p = config.PRODUCTS[product_key]
    out = cache_path(product_key)
    if _done(out, force):
        if verbose:
            print(f"  [cached] {out.name}")
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    lon0, lon1, lat0, lat1 = config.REQUEST_BOX
    # The monthly objective analysis is stamped mid-month, so its window has
    # to be widened to the containing months or the request returns nothing.
    start, end = config.RUN.obs_start, config.RUN.obs_end
    if product_key == "insitu_oa":
        start = start.replace(day=1) - pd.Timedelta("31D")
        end = end.replace(day=1) + pd.Timedelta("62D")

    kwargs = dict(
        dataset_id=p.dataset_id,
        minimum_longitude=lon0,
        maximum_longitude=lon1,
        minimum_latitude=lat0,
        maximum_latitude=lat1,
        start_datetime=start.strftime("%Y-%m-%dT%H:%M:%S"),
        end_datetime=end.strftime("%Y-%m-%dT%H:%M:%S"),
        output_directory=str(out.parent),
        output_filename=out.name,
        overwrite=True,
        disable_progress_bar=True,
    )
    requested = [v for v in p.vars]
    if requested:
        kwargs["variables"] = requested

    if verbose:
        print(f"  [fetch ] {p.dataset_id} -> {out.name}")
    cm.subset(**kwargs)
    return out


def fetch_cmems_tracks(force: bool = False, verbose: bool = True) -> Path:
    """Along-track L3 sea level, one subset per altimeter mission.

    ``copernicusmarine.subset`` writes along-track output as a *directory*
    holding one file per platform, so each mission is requested into its own
    folder and the notebook opens whatever arrived.  Missions with no pass
    over the domain in the window simply produce nothing, which is normal and
    not an error.
    """
    import copernicusmarine as cm

    p = config.PRODUCTS["duacs_l3"]
    root = config.OBS_ROOT / "ssh" / f"duacs_l3_{config.RUN.tag}"
    if _done(root, force):
        if verbose:
            print(f"  [cached] {root.name}")
        return root
    root.mkdir(parents=True, exist_ok=True)

    lon0, lon1, lat0, lat1 = config.REQUEST_BOX
    for ds_id in p.dataset_id.split(","):
        ds_id = ds_id.strip()
        short = ds_id.split("_nrt_")[-1].split("-l3")[0]
        sub = root / short
        if _done(sub, force):
            continue
        try:
            cm.subset(
                dataset_id=ds_id,
                minimum_longitude=lon0,
                maximum_longitude=lon1,
                minimum_latitude=lat0,
                maximum_latitude=lat1,
                start_datetime=config.RUN.obs_start.strftime("%Y-%m-%dT%H:%M:%S"),
                end_datetime=config.RUN.obs_end.strftime("%Y-%m-%dT%H:%M:%S"),
                output_directory=str(sub),
                output_filename="track.nc",
                overwrite=True,
                disable_progress_bar=True,
            )
            got = list(sub.rglob("*.nc"))
            if verbose:
                print(f"  [fetch ] {short:6s} -> {len(got)} file(s)")
        except Exception as exc:  # a mission with no pass raises rather than returning empty
            if verbose:
                print(f"  [none  ] {short:6s} ({type(exc).__name__})")
            shutil.rmtree(sub, ignore_errors=True)
    return root


def open_tracks(root: Path | None = None) -> pd.DataFrame:
    """Load every along-track file into one tidy frame.

    Returns columns ``time, lon, lat, sla, mission``.  Longitudes are wrapped
    to [-180, 180) to match the model grid.

    The mission label is taken from the filename, which the Copernicus
    subset names after the platform (``Sentinel-3A.nc``, ``Haiyang-2B.nc``,
    ``SWOT_nadir_28days.nc``), rather than from the directory, which carries
    only the short dataset code.
    """
    root = root or (config.OBS_ROOT / "ssh" / f"duacs_l3_{config.RUN.tag}")
    frames = []
    for f in sorted(Path(root).rglob("*.nc")):
        ds = xr.open_dataset(f)
        var = next((v for v in ("sla_filtered", "sla_unfiltered", "sla") if v in ds), None)
        if var is None:
            ds.close()
            continue
        lon = ds["longitude"].values
        lon = np.where(lon > 180, lon - 360, lon)
        frames.append(
            pd.DataFrame(
                {
                    "time": pd.to_datetime(ds["time"].values),
                    "lon": lon,
                    "lat": ds["latitude"].values,
                    "sla": ds[var].values,
                    "mission": f.stem,
                }
            )
        )
        ds.close()
    if not frames:
        return pd.DataFrame(columns=["time", "lon", "lat", "sla", "mission"])
    df = pd.concat(frames, ignore_index=True)
    return df.dropna(subset=["sla"]).sort_values("time").reset_index(drop=True)


# --------------------------------------------------------------------------
# NASA PO.DAAC
# --------------------------------------------------------------------------


def fetch_podaac(product_key: str, force: bool = False, verbose: bool = True,
                 max_workers: int = 6) -> Path:
    """Subset and cache one PO.DAAC product via lazy granule access.

    The granules stay on NASA's servers; ``earthaccess.open`` gives file-like
    objects that fetch only the byte ranges covering the requested box, and
    the per-day subsets are concatenated and written locally.
    """
    import earthaccess
    from concurrent.futures import ThreadPoolExecutor

    p = config.PRODUCTS[product_key]
    out = cache_path(product_key)
    if _done(out, force):
        if verbose:
            print(f"  [cached] {out.name}")
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    earthaccess.login(strategy="netrc")
    lon0, lon1, lat0, lat1 = config.REQUEST_BOX
    results = earthaccess.search_data(
        short_name=p.dataset_id,
        temporal=(config.RUN.obs_start.strftime("%Y-%m-%d"),
                  config.RUN.obs_end.strftime("%Y-%m-%d")),
        bounding_box=(lon0, lat0, lon1, lat1),
        count=500,
    )
    if not results:
        raise RuntimeError(f"no granules for {p.dataset_id} in the run window")
    if verbose:
        print(f"  [fetch ] {p.dataset_id}: {len(results)} granules")

    handles = earthaccess.open(results)
    want = [v for v in p.vars]

    def one(fh):
        ds = xr.open_dataset(fh, chunks={})
        ds = _normalise_podaac(ds)
        tval = _granule_time(ds)
        keep = [v for v in want if v in ds]
        sub = ds[keep].sel(lat=slice(lat0, lat1), lon=slice(lon0, lon1))
        # In the SMAP L3 files ``time`` is a singleton dimension that the data
        # variables do not carry, so selecting the variables drops it and the
        # concatenation below would produce a time axis with no coordinate.
        # Re-attach it explicitly from the granule.
        if "time" in sub.dims:
            if sub.sizes["time"] == 1:
                sub = sub.squeeze("time", drop=True)
            else:
                return sub.load()
        sub = sub.expand_dims(time=[tval])
        return sub.load()

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        pieces = list(ex.map(one, handles))

    ds = xr.concat([p_ for p_ in pieces if p_ is not None], dim="time").sortby("time")
    ds.attrs["source_collection"] = p.dataset_id
    ds.attrs["citation"] = p.citation
    ds.to_netcdf(out)
    for d in pieces:
        d.close()
    return out


def _granule_time(ds: xr.Dataset) -> pd.Timestamp:
    """The nominal valid time of one granule.

    Prefers the file's own ``time`` coordinate.  Falls back to the midpoint
    of ``time_coverage_start`` and ``time_coverage_end``, which for an 8-day
    running mean is the centre of the averaging window - the time the field
    actually represents.
    """
    if "time" in ds.variables:
        t = pd.to_datetime(np.atleast_1d(ds["time"].values)[0])
        if not pd.isna(t):
            return t
    a0 = ds.attrs.get("time_coverage_start")
    a1 = ds.attrs.get("time_coverage_end")
    t0 = pd.to_datetime(a0, errors="coerce", format="ISO8601")
    t1 = pd.to_datetime(a1, errors="coerce", format="ISO8601")
    if pd.isna(t0) or pd.isna(t1):
        raise ValueError(f"cannot determine a time for granule: {a0!r} to {a1!r}")
    return t0 + (t1 - t0) / 2


def _normalise_podaac(ds: xr.Dataset) -> xr.Dataset:
    """Give every PO.DAAC product the same coordinate names and orientation.

    GHRSST L4 files use ``lat``/``lon``; the SMAP L3 files use
    ``latitude``/``longitude`` and store longitude on 0-360.  Both are
    converted to ``lat``/``lon`` with longitude on -180 to 180 and latitude
    ascending, so a single ``sel(slice(...))`` works for all of them.
    """
    ren = {}
    if "latitude" in ds.dims or "latitude" in ds.coords:
        ren["latitude"] = "lat"
    if "longitude" in ds.dims or "longitude" in ds.coords:
        ren["longitude"] = "lon"
    if ren:
        ds = ds.rename(ren)
    if "lon" in ds.coords and float(ds["lon"].max()) > 180.0:
        ds = ds.assign_coords(lon=(((ds["lon"] + 180) % 360) - 180)).sortby("lon")
    if "lat" in ds.coords and ds["lat"].size > 1 and ds["lat"][0] > ds["lat"][-1]:
        ds = ds.sortby("lat")
    if "time" not in ds.dims and "time" in ds.coords:
        ds = ds.expand_dims("time")
    return ds


# --------------------------------------------------------------------------
# UHSLC tide gauges
# --------------------------------------------------------------------------


def fetch_gauge(gauge: config.Gauge, force: bool = False, verbose: bool = True) -> Path:
    """Download one UHSLC fast-delivery hourly record (the whole record)."""
    out = config.OBS_ROOT / "tides" / f"uhslc_h{gauge.uhslc_id}.nc"
    out.parent.mkdir(parents=True, exist_ok=True)
    if _done(out, force):
        if verbose:
            print(f"  [cached] {out.name}")
        return out
    url = config.UHSLC_HOURLY_URL.format(id=gauge.uhslc_id)
    if verbose:
        print(f"  [fetch ] {gauge.name} ({gauge.uhslc_id})")
    urllib.request.urlretrieve(url, out)
    return out


def load_gauge(gauge: config.Gauge) -> pd.Series:
    """One gauge's hourly sea level as a float Series indexed by time, in metres.

    UHSLC stores sea level in millimetres relative to the station datum, with
    a fill value for gaps.  Both are handled here, so everything downstream
    works in metres.
    """
    path = config.OBS_ROOT / "tides" / f"uhslc_h{gauge.uhslc_id}.nc"
    ds = xr.open_dataset(path)
    da = ds["sea_level"].squeeze(drop=True)
    s = pd.Series(np.asarray(da.values, dtype="float64"),
                  index=pd.to_datetime(ds["time"].values), name=gauge.name)
    units = str(da.attrs.get("units", "")).lower()
    if "milli" in units or units in ("mm",):
        s = s / 1000.0
    ds.close()
    return s.dropna()


# --------------------------------------------------------------------------
# In-situ profiles
# --------------------------------------------------------------------------

#: Column names of the Copernicus in-situ catalogue files.  They are declared
#: in a ``#``-prefixed comment line, which pandas treats as a comment, so the
#: names have to be supplied explicitly.
INDEX_COLUMNS = [
    "product_id", "file_name",
    "geospatial_lat_min", "geospatial_lat_max",
    "geospatial_lon_min", "geospatial_lon_max",
    "time_coverage_start", "time_coverage_end",
    "institution", "date_update", "data_mode", "parameters",
]


def fetch_insitu_index(force: bool = False, verbose: bool = True) -> Path:
    """Download the in-situ catalogue index files.

    The in-situ product is not a grid: it is several hundred thousand files,
    one per platform per month.  The index lists every file with its spatial
    and temporal bounds, so the right handful can be chosen before anything
    large is transferred.
    """
    import copernicusmarine as cm

    out = config.OBS_ROOT / "ts" / "index"
    if _done(out, force) and (out / "index_monthly.txt").exists():
        if verbose:
            print(f"  [cached] in-situ index")
        return out
    out.mkdir(parents=True, exist_ok=True)
    if verbose:
        print("  [fetch ] in-situ catalogue index (~270 MB)")
    cm.get(
        dataset_id=config.PRODUCTS["insitu_profiles"].dataset_id,
        index_parts=True,
        output_directory=str(out),
        no_directories=True,
        overwrite=True,
        disable_progress_bar=True,
    )
    return out


def select_profiles(
    index_dir: Path | None = None,
    which: tuple[str, ...] = ("index_monthly.txt", "index_latest.txt"),
    data_types: tuple[str, ...] = ("PR",),
    require: tuple[str, ...] = ("TEMP", "PSAL"),
    verbose: bool = True,
) -> pd.DataFrame:
    """Rows of the index that could contain a usable profile in this domain.

    Selection is on four conditions, all applied to the index alone:

    1. the file's bounding box overlaps the model domain,
    2. its time coverage overlaps the run window,
    3. its data type is ``PR`` (a vertical profile, as opposed to ``TS`` time
       series, ``TG`` tide gauge or ``RV`` radial velocity),
    4. it reports both temperature and salinity.

    Overlap is tested on the file's declared bounds, which are generous for
    a drifting float, so the result is a superset: the actual positions are
    checked again after the files are opened.
    """
    index_dir = index_dir or (config.OBS_ROOT / "ts" / "index")
    lon0, lon1, lat0, lat1 = config.REQUEST_BOX
    t0, t1 = config.RUN.obs_start, config.RUN.obs_end

    frames = []
    for name in which:
        f = Path(index_dir) / name
        if not f.exists():
            continue
        df = pd.read_csv(f, comment="#", header=None, names=INDEX_COLUMNS,
                         low_memory=False)
        df["index_file"] = name
        frames.append(df)
    if not frames:
        raise FileNotFoundError(f"no index files in {index_dir}")
    df = pd.concat(frames, ignore_index=True)
    n_all = len(df)

    for c in ("geospatial_lat_min", "geospatial_lat_max",
              "geospatial_lon_min", "geospatial_lon_max"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["t_start"] = pd.to_datetime(df["time_coverage_start"], errors="coerce", utc=True).dt.tz_localize(None)
    df["t_end"] = pd.to_datetime(df["time_coverage_end"], errors="coerce", utc=True).dt.tz_localize(None)

    box = (
        (df["geospatial_lon_min"] <= lon1) & (df["geospatial_lon_max"] >= lon0)
        & (df["geospatial_lat_min"] <= lat1) & (df["geospatial_lat_max"] >= lat0)
    )
    when = (df["t_start"] <= t1) & (df["t_end"] >= t0)

    # The data type is the third underscore-separated token of the basename,
    # e.g. GL_PR_PF_6903248_202611.nc -> PR.
    base = df["file_name"].astype(str).str.rsplit("/", n=1).str[-1]
    parts = base.str.split("_")
    dtype = parts.str[1]
    platform = parts.str[2]
    kind = df["parameters"].fillna("")
    has = pd.Series(True, index=df.index)
    for p in require:
        has &= kind.str.contains(p, regex=False)

    sel = df[box & when & dtype.isin(data_types) & has].copy()
    sel["platform_type"] = platform[sel.index]
    sel["basename"] = base[sel.index]
    sel = sel.drop_duplicates(subset="basename")

    if verbose:
        print(f"  index: {n_all} rows -> {len(sel)} candidate profile files "
              f"({sel['platform_type'].value_counts().to_dict()})")
    return sel.reset_index(drop=True)


def fetch_profiles(selection: pd.DataFrame, force: bool = False,
                   verbose: bool = True) -> Path:
    """Download the selected in-situ files."""
    import copernicusmarine as cm

    out = config.OBS_ROOT / "ts" / f"profiles_{config.RUN.tag}"
    out.mkdir(parents=True, exist_ok=True)
    have = {f.name for f in out.glob("*.nc")}
    todo = selection[~selection["basename"].isin(have)] if not force else selection
    if todo.empty:
        if verbose:
            print(f"  [cached] {len(have)} profile files")
        return out

    listing = out.parent / f"filelist_{config.RUN.tag}.txt"
    listing.write_text("\n".join(todo["file_name"].astype(str)) + "\n")
    if verbose:
        print(f"  [fetch ] {len(todo)} in-situ files")
    cm.get(
        dataset_id=config.PRODUCTS["insitu_profiles"].dataset_id,
        file_list=str(listing),
        output_directory=str(out),
        no_directories=True,
        overwrite=force,
        disable_progress_bar=True,
    )
    return out


def load_profiles(root: Path | None = None, qc_accept: tuple[int, ...] = (1, 2),
                  verbose: bool = True) -> pd.DataFrame:
    """Every observed T/S level, as one tidy frame.

    Columns: ``file, platform, time, lon, lat, depth, temp, salt``.

    Quality control
    ---------------
    The in-situ TAC attaches a QC flag to every value on the IOC scale.
    Only flags in ``qc_accept`` are kept - by default 1 (good) and 2
    (probably good).  Dropping 3 and 4 matters: a float with a drifting
    conductivity cell can report salinities that are wrong by several tenths,
    which would appear here as model error.

    Depth is taken from ``DEPH`` where present, otherwise converted from
    ``PRES`` with the TEOS-10 relation, which needs latitude and is therefore
    done per profile rather than with a single constant.
    """
    import gsw

    root = root or (config.OBS_ROOT / "ts" / f"profiles_{config.RUN.tag}")
    rows = []
    files = sorted(Path(root).glob("*.nc"))
    for f in files:
        try:
            ds = xr.open_dataset(f)
        except Exception:
            continue
        try:
            if not {"TEMP", "PSAL"} <= set(ds.variables):
                continue
            time = pd.to_datetime(np.asarray(ds["TIME"].values))
            lat = np.asarray(ds["LATITUDE"].values, dtype="float64")
            lon = np.asarray(ds["LONGITUDE"].values, dtype="float64")
            lon = np.where(lon > 180, lon - 360, lon)

            temp = np.asarray(ds["TEMP"].values, dtype="float64")
            salt = np.asarray(ds["PSAL"].values, dtype="float64")
            temp = _apply_qc(temp, ds, "TEMP_QC", qc_accept)
            salt = _apply_qc(salt, ds, "PSAL_QC", qc_accept)

            if "DEPH" in ds:
                depth = np.asarray(ds["DEPH"].values, dtype="float64")
                depth = _apply_qc(depth, ds, "DEPH_QC", qc_accept)
            elif "PRES" in ds:
                pres = _apply_qc(np.asarray(ds["PRES"].values, dtype="float64"),
                                 ds, "PRES_QC", qc_accept)
                depth = -gsw.z_from_p(pres, lat[:, None])
            else:
                continue

            n_prof, n_lev = temp.shape[0], temp.shape[-1]
            for k in range(n_prof):
                good = np.isfinite(temp[k]) & np.isfinite(depth[k])
                if not good.any():
                    continue
                rows.append(
                    pd.DataFrame(
                        {
                            "file": f.name,
                            "platform": f.name.split("_")[2] if len(f.name.split("_")) > 2 else "",
                            "time": time[k],
                            "lon": lon[k],
                            "lat": lat[k],
                            "depth": depth[k][good],
                            "temp": temp[k][good],
                            "salt": salt[k][good],
                        }
                    )
                )
        finally:
            ds.close()

    if not rows:
        return pd.DataFrame(columns=["file", "platform", "time", "lon", "lat",
                                     "depth", "temp", "salt"])
    df = pd.concat(rows, ignore_index=True)
    lon0, lon1, lat0, lat1 = config.DOMAIN
    inside = df["lon"].between(lon0, lon1) & df["lat"].between(lat0, lat1)
    in_time = df["time"].between(config.RUN.start, config.RUN.end)
    out = df[inside & in_time].reset_index(drop=True)
    if verbose:
        print(f"  profiles: {len(files)} files -> {out.groupby(['file','time']).ngroups} casts "
              f"inside the domain and window, {len(out)} levels")
    return out


def _apply_qc(values: np.ndarray, ds: xr.Dataset, flag_name: str,
              accept: tuple[int, ...]) -> np.ndarray:
    """Set values whose QC flag is not accepted to NaN."""
    if flag_name not in ds:
        return values
    flags = np.asarray(ds[flag_name].values)
    try:
        flags = flags.astype("int16")
    except (TypeError, ValueError):
        flags = np.array([[int(x) if str(x).strip().isdigit() else 0 for x in row]
                          for row in np.atleast_2d(flags)])
    keep = np.isin(flags, accept)
    out = values.copy()
    out[~keep] = np.nan
    return out


# --------------------------------------------------------------------------
# Inventory
# --------------------------------------------------------------------------


def inventory() -> pd.DataFrame:
    """What is in the cache, and what each file covers.

    Printed in the notebook so the provenance of every number is visible
    without opening a file.
    """
    rows = []
    for key, p in config.PRODUCTS.items():
        if key == "duacs_l3":
            path = config.OBS_ROOT / "ssh" / f"duacs_l3_{config.RUN.tag}"
            size = sum(f.stat().st_size for f in path.rglob("*.nc")) if path.exists() else 0
            n = len(list(path.rglob("*.nc"))) if path.exists() else 0
            rows.append({"key": key, "variable": p.variable, "source": p.source,
                         "present": path.exists(), "size_MB": round(size / 1e6, 1),
                         "detail": f"{n} track files", "resolution": p.resolution})
            continue
        if key == "uhslc":
            d = config.OBS_ROOT / "tides"
            files = sorted(d.glob("uhslc_h*.nc")) if d.exists() else []
            size = sum(f.stat().st_size for f in files)
            rows.append({"key": key, "variable": p.variable, "source": p.source,
                         "present": bool(files), "size_MB": round(size / 1e6, 1),
                         "detail": f"{len(files)} stations", "resolution": p.resolution})
            continue
        if key == "insitu_profiles":
            # Individual profiles arrive as one file per platform-month, in a
            # directory, not as a single cached NetCDF.
            d = config.OBS_ROOT / "ts" / f"profiles_{config.RUN.tag}"
            files = sorted(d.glob("*.nc")) if d.exists() else []
            size = sum(f.stat().st_size for f in files)
            rows.append({"key": key, "variable": p.variable, "source": p.source,
                         "present": bool(files), "size_MB": round(size / 1e6, 1),
                         "detail": f"{len(files)} platform files", "resolution": p.resolution})
            continue
        path = cache_path(key)
        if path.exists():
            try:
                ds = xr.open_dataset(path)
                # ``time`` may be a dimension without a coordinate variable
                # (several PO.DAAC products concatenate that way), so check
                # the dimension as well as the coordinate.
                if "time" in ds.coords or "time" in ds.variables:
                    t = pd.to_datetime(ds["time"].values)
                    detail = f"{t[0]:%Y-%m-%d} to {t[-1]:%Y-%m-%d}, n={t.size}"
                elif "time" in ds.dims:
                    detail = f"{ds.sizes['time']} time steps, no time coordinate"
                else:
                    detail = "no time axis"
                ds.close()
            except Exception as exc:
                detail = f"unreadable: {type(exc).__name__}"
            size = path.stat().st_size / 1e6
        else:
            detail, size = "not downloaded", 0.0
        rows.append({"key": key, "variable": p.variable, "source": p.source,
                     "present": path.exists(), "size_MB": round(size, 1),
                     "detail": detail, "resolution": p.resolution})
    return pd.DataFrame(rows).sort_values(["variable", "key"]).reset_index(drop=True)
