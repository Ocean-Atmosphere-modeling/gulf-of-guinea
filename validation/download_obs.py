#!/usr/bin/env python
"""
Populate the observation cache for one run.

Run this once before the notebook.  Everything it writes goes to
``gogval.config.OBS_ROOT``; re-running costs nothing because each step skips
a product that is already cached.

    python download_obs.py                # everything
    python download_obs.py --only sst     # one variable group
    python download_obs.py --force sst    # re-download it

Submitted as a Slurm job by ``job_download_obs.sh``.
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gogval import config, obs  # noqa: E402


def _run(label, fn, *a, **kw):
    """Run one download step, timing it and surviving its failure.

    A product that is unavailable must not stop the rest: the notebook
    reports what is missing rather than silently substituting anything.
    """
    t0 = time.time()
    print(f"\n=== {label} ===", flush=True)
    try:
        out = fn(*a, **kw)
        print(f"--- {label}: ok in {time.time()-t0:.0f}s -> {out}", flush=True)
        return True
    except Exception:
        print(f"--- {label}: FAILED after {time.time()-t0:.0f}s", flush=True)
        traceback.print_exc()
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", nargs="*", default=None,
                    choices=["sst", "sss", "ssh", "ts", "tides"],
                    help="limit to these variable groups")
    ap.add_argument("--force", nargs="*", default=[],
                    help="product keys (or group names) to re-download")
    ap.add_argument("--skip-podaac", action="store_true",
                    help="skip the NASA products (useful without ~/.netrc)")
    args = ap.parse_args(argv)

    groups = args.only or ["sst", "sss", "ssh", "ts", "tides"]
    force = set(args.force)
    config.ensure_dirs()

    print(f"run            : {config.RUN.folder}")
    print(f"window         : {config.RUN.start} -> {config.RUN.end}")
    print(f"observation box: {config.REQUEST_BOX}")
    print(f"cache          : {config.OBS_ROOT}")

    ok = {}

    if "sst" in groups:
        ok["ostia"] = _run("OSTIA SST (CMEMS)", obs.fetch_cmems, "ostia",
                           force="ostia" in force or "sst" in force)
        if not args.skip_podaac:
            ok["mur"] = _run("MUR SST (PO.DAAC)", obs.fetch_podaac, "mur",
                             force="mur" in force or "sst" in force)
            ok["remss"] = _run("REMSS MW_IR SST (PO.DAAC)", obs.fetch_podaac, "remss",
                               force="remss" in force or "sst" in force)

    if "sss" in groups:
        ok["multiobs_sss"] = _run("MULTIOBS SSS (CMEMS)", obs.fetch_cmems, "multiobs_sss",
                                  force="multiobs_sss" in force or "sss" in force)
        if not args.skip_podaac:
            ok["smap_rss"] = _run("SMAP RSS SSS (PO.DAAC)", obs.fetch_podaac, "smap_rss",
                                  force="smap_rss" in force or "sss" in force)
            ok["smap_jpl"] = _run("SMAP JPL SSS (PO.DAAC)", obs.fetch_podaac, "smap_jpl",
                                  force="smap_jpl" in force or "sss" in force)

    if "ssh" in groups:
        ok["duacs_l4"] = _run("DUACS L4 SLA (CMEMS)", obs.fetch_cmems, "duacs_l4",
                              force="duacs_l4" in force or "ssh" in force)
        ok["duacs_l3"] = _run("DUACS L3 along-track (CMEMS)", obs.fetch_cmems_tracks,
                              force="duacs_l3" in force or "ssh" in force)

    if "ts" in groups:
        ok["insitu_oa"] = _run("In-situ T/S objective analysis (CMEMS)",
                               obs.fetch_cmems, "insitu_oa",
                               force="insitu_oa" in force or "ts" in force)
        if _run("In-situ catalogue index (CMEMS)", obs.fetch_insitu_index,
                force="index" in force):
            try:
                sel = obs.select_profiles()
                sel.to_csv(config.OBS_ROOT / "ts" / f"selection_{config.RUN.tag}.csv",
                           index=False)
                ok["insitu_profiles"] = _run("In-situ profiles (CMEMS)",
                                             obs.fetch_profiles, sel,
                                             force="insitu_profiles" in force or "ts" in force)
            except Exception:
                traceback.print_exc()
                ok["insitu_profiles"] = False

    if "tides" in groups:
        good = []
        for g in config.GAUGES:
            good.append(_run(f"UHSLC {g.name}", obs.fetch_gauge, g,
                             force="uhslc" in force or "tides" in force))
        ok["uhslc"] = any(good)

    print("\n=== inventory ===")
    print(obs.inventory().to_string(index=False))

    failed = [k for k, v in ok.items() if not v]
    print("\n=== summary ===")
    print(f"succeeded: {sorted(k for k, v in ok.items() if v)}")
    print(f"failed   : {sorted(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
