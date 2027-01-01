#!/usr/bin/env python3
"""Fetch missing hourly NOAA HRRR DSWRF values for the Chelsea location.

The historical solar series is seeded from the existing processed data. This job only
requests missing hours, so it never re-downloads/reprocesses the full historical span.
An hour that fails is skipped and tried again on later runs for RETRY_WINDOW.
"""
from __future__ import annotations
import argparse, json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import pandas as pd
from ingest_data import rebuild_office_view, update_manifest

LAT, LON = 42.2679590328983, -84.03558671500066
SOLAR_PATH = Path("data/solar/history.csv.gz")
RETRY_WINDOW = pd.Timedelta(days=14)

def datasets_from_herbie(h, search):
    obj = h.xarray(search=search)
    if isinstance(obj, (list, tuple)): return [x for x in obj if x is not None]
    return [obj]

def find_dswrf(datasets):
    for ds in datasets:
        for name in ds.data_vars:
            var = ds[name]
            meta = " ".join(str(var.attrs.get(k, "")) for k in ("long_name", "GRIB_name", "standard_name")).lower()
            if name.lower() in {"sdswrf", "dswrf", "ssrd"} or "downward short-wave" in meta or "downward shortwave" in meta:
                return ds, name
    raise RuntimeError("HRRR response did not contain a recognized DSWRF variable")

def sample_nearest(ds, name):
    lat_name = next((n for n in ds.coords if n.lower() in ("latitude", "lat")), None)
    lon_name = next((n for n in ds.coords if n.lower() in ("longitude", "lon")), None)
    if not lat_name or not lon_name: raise RuntimeError("HRRR latitude/longitude coordinates not found")
    lat2d, lon2d = ds[lat_name].values, ds[lon_name].values
    target_lon = LON + 360 if np.nanmax(lon2d) > 180 else LON
    dist2 = (lat2d-LAT)**2 + (np.cos(np.deg2rad(LAT))*(lon2d-target_lon))**2
    iy, ix = np.unravel_index(np.nanargmin(dist2), dist2.shape)
    da = ds[name].squeeze()
    value = float(da.isel(y=iy, x=ix).values) if "y" in da.dims and "x" in da.dims else float(da.values[iy,ix])
    return value, da.attrs

def fetch_hour(valid_time: pd.Timestamp) -> float:
    from herbie import Herbie
    # f01 from the preceding HRRR initialization is valid at valid_time.
    init_time = (valid_time - pd.Timedelta(hours=1)).to_pydatetime().replace(tzinfo=None)
    h = Herbie(init_time, model="hrrr", product="sfc", fxx=1, priority=["aws"])
    errors=[]
    data=[]
    for pattern in (r":DSWRF:surface.*ave fcst", r":DSWRF:surface"):
        try:
            data = datasets_from_herbie(h, pattern)
            if data: break
        except Exception as exc: errors.append(f"{pattern}: {exc}")
    if not data: raise RuntimeError("No HRRR DSWRF field found. " + " | ".join(errors))
    ds, name = find_dswrf(data)
    raw, attrs = sample_nearest(ds, name)
    units = str(attrs.get("units", "")).lower().replace(" ", "")
    long_name = str(attrs.get("long_name", "")).lower()
    if units in {"w/m^2", "wm**-2", "wm-2", "w/m2"} or ("watt" in long_name and ("flux" in long_name or "radiation" in long_name)):
        value = raw
    elif units in {"j/m^2", "jm**-2", "jm-2", "j/m2"}:
        value = raw / 3600.0
    else:
        raise RuntimeError(f"Unrecognized HRRR DSWRF units {units!r}; refusing to guess")
    return max(0.0, value)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path",type=Path,default=SOLAR_PATH)
    ap.add_argument("--max-hours",type=int,default=48,help="Maximum missing hours to retrieve on this run")
    ap.add_argument("--end-delay-hours",type=int,default=2,help="Wait this many hours for HRRR archive availability")
    args=ap.parse_args()
    if args.path.exists():
        existing=pd.read_csv(args.path,compression="gzip")
        existing["timestamp_utc"]=pd.to_datetime(existing["timestamp_utc"],utc=True)
    else:
        existing=pd.DataFrame(columns=["timestamp_utc","solar_intensity_W_m2","solar_source"])
    now=pd.Timestamp(datetime.now(timezone.utc))
    end=(now.floor("h")-pd.Timedelta(hours=args.end_delay_hours))
    if existing.empty:
        start=end-pd.Timedelta(hours=args.max_hours-1)
    else:
        latest=pd.to_datetime(existing["timestamp_utc"],utc=True).max()
        # Everything after the newest record, plus recent holes left by failed hours.
        # The minute-level seed history is not on the hourly grid, so never look before it ends.
        hourly=existing.loc[existing["solar_source"].str.contains("hourly",na=False),"timestamp_utc"]
        start=latest.floor("h")+pd.Timedelta(hours=1) if hourly.empty else max(hourly.min(),latest-RETRY_WINDOW).ceil("h")
    have=set(existing["timestamp_utc"])
    hours=[t for t in pd.date_range(start=start,end=end,freq="h") if t not in have] if start<=end else []
    if args.max_hours>0: hours=hours[:args.max_hours]
    if not hours:
        print("No missing HRRR hours are currently eligible."); return
    print(f"Fetching {len(hours)} missing HRRR solar hour(s): {hours[0]} through {hours[-1]}")
    added=[]
    for ts in hours:
        try:
            value=fetch_hour(ts)
        except Exception as exc:
            print(f"::warning::Solar value for {ts.isoformat()} unavailable, will retry on a later run: {exc}".replace("\n"," "))
            continue
        added.append({"timestamp_utc":ts,"solar_intensity_W_m2":value,"solar_source":"NOAA HRRR DSWRF hourly; nearest Chelsea grid cell"})
        print(f"{ts.isoformat()} {value:.2f} W/m2")
    if not added: raise SystemExit("None of the requested HRRR hours could be retrieved.")
    combined=pd.concat([existing,pd.DataFrame(added)],ignore_index=True)
    combined=combined.sort_values("timestamp_utc").drop_duplicates("timestamp_utc",keep="last")
    combined["timestamp_utc"]=pd.to_datetime(combined["timestamp_utc"],utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    args.path.parent.mkdir(parents=True,exist_ok=True)
    combined.to_csv(args.path,index=False,compression={"method":"gzip","mtime":0},float_format="%.4f")
    manifest_path=args.path.parent.parent/"manifest.json"
    if manifest_path.exists():
        manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
        ds=manifest.get("datasets",{}).get("solar",{})
        ds["record_count"]=int(len(combined))
        stamps=pd.to_datetime(combined["timestamp_utc"],utc=True)
        ds["coverage_start_utc"]=stamps.min().strftime("%Y-%m-%dT%H:%M:%SZ")
        ds["coverage_end_utc"]=stamps.max().strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest["updated_at_utc"]=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest_path.write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    repo_root = args.path.resolve().parent.parent.parent
    rebuild_office_view(repo_root)
    update_manifest(repo_root)
    print(f"Solar history now contains {len(combined):,} records; rebuilt the office viewer timeline")

if __name__=="__main__": main()
