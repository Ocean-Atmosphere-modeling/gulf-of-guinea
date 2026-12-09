"""
Paths, run metadata and the observation-product registry.

Everything machine-specific lives here, so the rest of ``gogval`` and the
notebook contain no absolute paths.  The defaults match the Amarel layout
described in ``bash_scripts/site.conf``; each can be overridden with an
environment variable of the same name.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

#: Root of the shared Gulf of Guinea data tree (``DATA_ROOT`` in site.conf).
DATA_ROOT = Path(os.environ.get("DATA_ROOT", "/projects/f_omg_1/moa/africa"))

#: Where ROMS writes one folder per forecast cycle.
FORECAST_ROOT = DATA_ROOT / "out" / "forecast"

#: Cache for downloaded observations.  Deliberately OUTSIDE the git repo:
#: it holds a few GB and must not be committed.
OBS_ROOT = Path(os.environ.get("GOGVAL_OBS_ROOT", "/projects/f_omg_1/bhorwitz/validation_data"))

#: Where this notebook writes its figures and tables.
OUT_ROOT = Path(os.environ.get("GOGVAL_OUT_ROOT", str(Path(__file__).resolve().parents[1] / "results")))

#: The ROMS grid file (static; carries the full-resolution bathymetry and mask).
GRID_FILE = Path(
    os.environ.get("GRID_FILE", str(DATA_ROOT / "data" / "imp_files" / "grd_GulfOfGuinea_4km.nc"))
)


# --------------------------------------------------------------------------
# The run under validation
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    """One ROMS forecast cycle.

    Attributes
    ----------
    folder
        The per-cycle output directory, ``<FORECAST_ROOT>/<start><suffix>``.
    tag
        The date stamp embedded in every output filename (``his_gog_<tag>_NNNN.nc``).
    start, end
        Window bounds as timestamps.  These are *read from the files* by
        :func:`gogval.model.run_window`; the values stored here are the
        nominal bounds used to request observations, padded outward by
        ``PAD`` so that interpolation onto the model times never extrapolates.
    """

    folder: Path
    tag: str
    start: pd.Timestamp
    end: pd.Timestamp

    #: Pad applied when requesting observations, so that daily products
    #: bracket the model window on both sides.
    PAD: pd.Timedelta = field(default=pd.Timedelta("2D"), repr=False)

    @property
    def obs_start(self) -> pd.Timestamp:
        return self.start - self.PAD

    @property
    def obs_end(self) -> pd.Timestamp:
        return self.end + self.PAD

    def files(self, kind: str) -> list[Path]:
        """Sorted list of ``kind`` files (``his``, ``avg``, ``qck``, ``rst``)."""
        pat = f"{kind}_gog_{self.tag}*.nc"
        return sorted(self.folder.glob(pat))


#: The run this notebook validates: the 38-day cycle started 2026-10-29.
RUN = Run(
    folder=FORECAST_ROOT / "20261029_bh535",
    tag="20261029",
    start=pd.Timestamp("2026-10-29 00:00"),
    end=pd.Timestamp("2026-12-06 00:00"),
)


# --------------------------------------------------------------------------
# Domain
# --------------------------------------------------------------------------

#: Model domain bounding box (lon_min, lon_max, lat_min, lat_max), read once
#: from the grid and hard-coded here so that observation requests can be
#: built without opening a 600 MB file.  Verified in the notebook against
#: the actual grid.
DOMAIN = (-15.25, 13.46, -10.00, 6.71)

#: Observation requests are made on a slightly larger box so that
#: interpolation onto the model grid never runs off the edge of the data.
REQUEST_BOX = (-16.0, 14.5, -11.0, 7.5)


# --------------------------------------------------------------------------
# Observation product registry
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Product:
    """One observational product.

    ``key``          short name used for cache filenames and table rows
    ``variable``     which model field it validates: sst | sss | ssh | ts
    ``source``       cmems | podaac | uhslc
    ``dataset_id``   the identifier used by the source's own API
    ``vars``         variables to request
    ``error_var``    the product's own uncertainty field, or None
    ``resolution``   nominal grid spacing / temporal sampling, for the tables
    ``citation``     how the product must be acknowledged
    """

    key: str
    variable: str
    source: str
    dataset_id: str
    vars: tuple[str, ...]
    error_var: str | None
    resolution: str
    citation: str
    note: str = ""


PRODUCTS: dict[str, Product] = {
    # ---------------- Sea surface temperature ----------------
    "ostia": Product(
        key="ostia",
        variable="sst",
        source="cmems",
        dataset_id="METOFFICE-GLO-SST-L4-NRT-OBS-SST-V2",
        vars=("analysed_sst", "analysis_error", "mask"),
        error_var="analysis_error",
        resolution="daily / 0.05 deg (~5.5 km)",
        citation="UK Met Office OSTIA, Copernicus Marine SST_GLO_SST_L4_NRT_OBSERVATIONS_010_001",
        note=(
            "Foundation SST: a gap-free L4 analysis of infrared + microwave + in situ "
            "data, nominally valid at the base of the diurnal thermocline (~10 m at "
            "night), NOT the skin temperature."
        ),
    ),
    "mur": Product(
        key="mur",
        variable="sst",
        source="podaac",
        dataset_id="MUR-JPL-L4-GLOB-v4.1",
        vars=("analysed_sst", "analysis_error", "mask"),
        error_var="analysis_error",
        resolution="daily / 0.01 deg (~1 km)",
        citation="JPL MUR MEaSUREs Project, GHRSST L4 MUR v4.1, NASA PO.DAAC",
        note="Multi-scale Ultra-high Resolution foundation SST analysis.",
    ),
    "remss": Product(
        key="remss",
        variable="sst",
        source="podaac",
        dataset_id="MW_IR_OI-REMSS-L4-GLOB-v5.1",
        vars=("analysed_sst", "analysis_error", "mask"),
        error_var="analysis_error",
        resolution="daily / 0.09 deg (~9 km)",
        citation="Remote Sensing Systems, GHRSST L4 MW_IR OI v5.1, NASA PO.DAAC",
        note=(
            "Microwave + infrared optimal interpolation.  The microwave component "
            "sees through cloud, so this product is less biased in persistently "
            "cloudy conditions than infrared-only analyses.  v5.1, not the v5.0 "
            "named on the slide: v5.0 was retired and has no granules in 2026."
        ),
    ),
    # ---------------- Sea surface salinity ----------------
    "multiobs_sss": Product(
        key="multiobs_sss",
        variable="sss",
        source="cmems",
        dataset_id="cmems_obs-mob_glo_phy-sss_nrt_multi_P1D",
        vars=("sos", "sos_error", "dos", "dos_error"),
        error_var="sos_error",
        resolution="daily / 0.125 deg",
        citation="Copernicus Marine MULTIOBS_GLO_PHY_S_SURFACE_MYNRT_015_013",
        note=(
            "Multi-observation L4 SSS: satellite L-band radiometry merged with in situ "
            "salinity.  `sos` is sea surface salinity, `dos` density."
        ),
    ),
    "smap_rss": Product(
        key="smap_rss",
        variable="sss",
        source="podaac",
        dataset_id="SMAP_RSS_L3_SSS_SMI_8DAY-RUNNINGMEAN_V6",
        vars=("sss_smap", "sss_smap_unc", "nobs"),
        error_var="sss_smap_unc",
        resolution="daily maps of an 8-day running mean / 0.25 deg (~70 km footprint)",
        citation="Remote Sensing Systems SMAP L3 SSS V6, NASA PO.DAAC",
        note=(
            "L-band radiometer SSS.  The 8-day running mean is a strong temporal "
            "low-pass: it cannot resolve the river-plume variability that dominates "
            "this domain on shorter timescales."
        ),
    ),
    "smap_jpl": Product(
        key="smap_jpl",
        variable="sss",
        source="podaac",
        dataset_id="SMAP_JPL_L3_SSS_CAP_8DAY-RUNNINGMEAN_V5",
        vars=("smap_sss", "smap_sss_uncertainty", "land_fraction"),
        error_var="smap_sss_uncertainty",
        resolution="daily maps of an 8-day running mean / 0.25 deg (~60 km footprint)",
        citation="JPL Combined Active-Passive SMAP L3 SSS V5.0, NASA PO.DAAC",
        note=(
            "Independent retrieval of the same SMAP radiometer brightness "
            "temperatures as smap_rss, using the Combined Active-Passive "
            "algorithm.  Comparing the two bounds the retrieval's own "
            "contribution to the difference from the model."
        ),
    ),
    # ---------------- Sea level ----------------
    "duacs_l4": Product(
        key="duacs_l4",
        variable="ssh",
        source="cmems",
        dataset_id="cmems_obs-sl_glo_phy-ssh_nrt_allsat-l4-duacs-0.125deg_P1D",
        vars=("sla", "adt", "err_sla", "ugosa", "vgosa"),
        error_var="err_sla",
        resolution="daily / 0.125 deg",
        citation="Copernicus Marine SEALEVEL_GLO_PHY_L4_NRT_008_046 (DUACS, AVISO+)",
        note=(
            "Gridded, multi-mission, DETIDED sea level anomaly relative to the "
            "1993-2012 mean, plus absolute dynamic topography.  Optimal "
            "interpolation smooths scales below roughly 100-150 km."
        ),
    ),
    # Along-track L3.  Several nadir altimeters fly over the domain in the
    # run window; all are merged into one matchup table.
    "duacs_l3": Product(
        key="duacs_l3",
        variable="ssh",
        source="cmems",
        dataset_id=(
            "cmems_obs-sl_glo_phy-ssh_nrt_s3a-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_s3b-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_s6a-hr-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_swon-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_c2n-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_h2b-l3-duacs_PT1S,"
            "cmems_obs-sl_glo_phy-ssh_nrt_al-l3-duacs_PT1S"
        ),
        vars=("sla_filtered", "sla_unfiltered", "mdt"),
        error_var=None,
        resolution="1 Hz along-track (~7 km) / 10-27 day repeat",
        citation="Copernicus Marine SEALEVEL_GLO_PHY_L3_NRT_008_044 (DUACS, AVISO+)",
        note=(
            "Un-gridded along-track SLA.  Retains wavelengths the L4 map smooths "
            "away, which is why it is used here as well as the gridded product."
        ),
    ),
    "uhslc": Product(
        key="uhslc",
        variable="ssh",
        source="uhslc",
        dataset_id="fast-delivery hourly",
        vars=("sea_level",),
        error_var=None,
        resolution="hourly / point",
        citation="University of Hawaii Sea Level Center, fast-delivery research-quality dataset",
        note=(
            "Tide-gauge sea level, WITH tides.  The only in-situ sea-level reference "
            "in the domain and the only one that can validate the modelled tide."
        ),
    ),
    # ---------------- Subsurface T and S ----------------
    "insitu_oa": Product(
        key="insitu_oa",
        variable="ts",
        source="cmems",
        dataset_id="cmems_obs-ins_glo_phy-temp-sal_nrt_oa_P1M",
        vars=("TEMP", "PSAL"),
        error_var=None,
        resolution="monthly / 0.25 deg / standard depth levels",
        citation="Copernicus Marine INSITU_GLO_PHY_TS_OA_NRT_013_002",
        note=(
            "Monthly objective analysis of in situ T and S profiles.  This is the "
            "timely stand-in for the EN.4.2.2 *analyses* on the slide: EN4.2.2 is "
            "released with a lag of several months and does not cover 2026."
        ),
    ),
    "insitu_profiles": Product(
        key="insitu_profiles",
        variable="ts",
        source="cmems",
        dataset_id="cmems_obs-ins_glo_phybgcwav_mynrt_na_irr",
        vars=("TEMP", "PSAL", "PRES", "DEPH"),
        error_var=None,
        resolution="irregular / individual profiles",
        citation="Copernicus Marine INSITU_GLO_PHYBGCWAV_DISCRETE_MYNRT_013_030",
        note=(
            "Individual quality-controlled profiles from Argo floats, gliders, CTDs "
            "and moorings.  The timely stand-in for the EN.4.2.2 *profile* "
            "collection on the slide."
        ),
    ),
}


def products_for(variable: str, sources: tuple[str, ...] | None = None) -> list[Product]:
    """All registered products validating ``variable``, optionally filtered by source."""
    out = [p for p in PRODUCTS.values() if p.variable == variable]
    if sources is not None:
        out = [p for p in out if p.source in sources]
    return out


# --------------------------------------------------------------------------
# Tide gauges
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Gauge:
    """One UHSLC tide-gauge station.

    ``record_end`` is the last timestamp in the fast-delivery file as checked
    on 2026-12-08.  Almost every Gulf of Guinea gauge stopped reporting years
    ago; see :data:`GAUGE_NOTE`.
    """

    uhslc_id: int
    name: str
    lon: float
    lat: float
    record_start: str
    record_end: str
    in_window: bool


#: Why the tide comparison uses historical gauge records.
GAUGE_NOTE = """
Only Ascension still reports into the run window, and only to 2026-10-31,
giving 72 hours of overlap.  Harmonic analysis needs at least 14.8 days to
separate M2 from S2, so NO gauge can be analysed over the run window itself.

Tidal constants are stationary over decades, however, so the comparison is
made between the model's constants (fitted to the 38-day run) and each
gauge's constants (fitted to its full historical record).  That is the
standard way tidal models are assessed, and it uses the gauges that stopped
reporting years ago just as well as the live one.
""".strip()


#: Stations whose fast-delivery file exists and lies inside the model domain.
GAUGES: tuple[Gauge, ...] = (
    Gauge(291, "Ascension", -14.417, -7.917, "1993-05-23", "2026-10-31", True),
    Gauge(234, "Pointe Noire", 11.833, -4.783, "2008-09-10", "2015-04-18", False),
    Gauge(231, "Takoradi", -1.745, 4.885, "2007-01-04", "2012-09-08", False),
    Gauge(816, "Port Sonara", 9.127, 4.007, "2008-06-23", "2011-06-25", False),
    Gauge(225, "Sao Tome", 6.737, 0.348, "1985-12-04", "2010-08-09", False),
    Gauge(233, "Lagos", 3.412, 6.423, "1992-08-02", "2009-04-17", False),
)

#: Stations inside the domain with no fast-delivery file at all (HTTP 404).
GAUGES_MISSING = {230: "Abidjan-Vridi", 236: "Luanda"}

UHSLC_HOURLY_URL = "https://uhslc.soest.hawaii.edu/data/netcdf/fast/hourly/h{id}.nc"


# --------------------------------------------------------------------------
# Tidal constituents
# --------------------------------------------------------------------------

#: Synodic period, in days, over which each pair of constituents separates.
#: A record must be at least this long for the pair to be resolved
#: independently (the Rayleigh criterion).
RAYLEIGH_PAIRS = {
    ("M2", "S2"): 14.77,
    ("M2", "N2"): 27.55,
    ("S2", "K2"): 182.62,
    ("K1", "O1"): 13.66,
    ("K1", "P1"): 182.62,
    ("M2", "K1"): 1.08,
}

#: Constituents fitted directly from a 38-day, 3-hourly record.
CONSTITUENTS = ("M2", "S2", "N2", "K1", "O1", "Q1", "M4", "MS4")

#: Constituents too close to a fitted one to be separated at this record
#: length, inferred from it instead.  Without this, the unresolved energy
#: leaks into the reference constituent with a phase set by the analysis
#: epoch, which biases S2 and K1 systematically across the whole grid.
#:
#: The amplitude ratios are the equilibrium-tide ratios; the phase offsets
#: are zero, i.e. the inferred constituent is assumed to keep the
#: equilibrium phase relationship to its reference.
#:
#: Measured effect, by fitting 38-day windows of the UHSLC records and
#: comparing with the constants from each gauge's full multi-decade record
#: (notebook section 8.2): the RMS complex error of the 38-day fit falls
#: from 0.0318 m to 0.0124 m for S2 and from 0.0179 m to 0.0060 m for K1,
#: while M2 is unchanged at 0.0045 m.
INFERRED = {
    "K2": {"reference": "S2", "amp_ratio": 0.27215, "phase_offset": 0.0},
    "P1": {"reference": "K1", "amp_ratio": 0.33093, "phase_offset": 0.0},
}

#: Nyquist period of the 3-hourly ``qck`` output, in hours.  Anything faster
#: than this is aliased; M4 (6.21 h) and MS4 (6.10 h) are close to it and
#: their amplitudes should be read as indicative only.
QCK_NYQUIST_HOURS = 6.0


def ensure_dirs() -> None:
    """Create the cache and results directories if they do not exist."""
    for d in (OBS_ROOT, OUT_ROOT):
        d.mkdir(parents=True, exist_ok=True)
    for sub in ("sst", "sss", "ssh", "ts", "tides"):
        (OBS_ROOT / sub).mkdir(parents=True, exist_ok=True)
        (OUT_ROOT / sub).mkdir(parents=True, exist_ok=True)
