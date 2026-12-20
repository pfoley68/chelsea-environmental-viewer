#!/usr/bin/env python3
"""Append missing hourly HRRR DSWRF solar values at the Chelsea location.

Only requests hours later than the latest record; historical backfill is never repeated.
The source variable's units are validated before conversion.
"""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

LAT, LON = 42.2679590328983, -84.03558671500066
DEFAULT_PATH = Path("data/solar/history.csv.gz")

def datasets_from_herbie(client, pattern):
    obj = client.xarray(search=pattern)
    return [x for x in obj if x is not None] if isinstance(obj, (list, tuple)) else [obj]

def find_dswrf(datasets):
    for ds in datasets:
        for name in ds.data_vars:
            if name.lower() in {"sdswrf", "dswrf", "ssrd"}:
                return ds, name
            meta = " ".join(str(ds[name].attrs.get(k, "")) for k in ("long_name", "GRIB_name", "standard_name")).lower()
            if "downward short-wave" in meta or "downward shortwave" in meta:
                return ds, name
    raise RuntimeError("HRRR results did not contain DSWRF")

def nearest_grid_value(ds, name):
    lat_name = next((k for k in ds.coords if k.lower() in ("latitude", "lat")), None)
    lon_name = next((k for k in ds.coords if k.lower() in ("longitude", "lon")), None)
    if not lat_name or not lon_name:
        raise RuntimeError(f"HRRR coordinates missing: {list(ds.coords)}")
    lat2d, lon2d = ds[lat_name].values, ds[lon_name].values
    target_lon = LON + 360 if np.nanmax(lon2d) > 180 else LON
    dist = (lat2d - LAT)**2 + (np.cos(np.deg2rad(LAT)) * (lon2d - target_lon))**2
    iy, ix = np.unravel_index(np.nanargmin(dist), dist.shape)
    da = ds[name].squeeze()
    if "y" in da.dims and "x" in da.dims:
        value = float(da.isel(y=iy, x=ix).values)
    elif da.ndim >= 2:
        value = float(da.values[iy, ix])
    else:
        raise RuntimeError(f"{name} is not a gridded field: dims={da.dims}")
    return value, dict(da.attrs)

def fetch_hour(valid_time: pd.Timestamp) -> float:
    from herbie import Herbie
    init_utc = (valid_time - pd.Timedelta(hours=1)).to_pydatetime().replace(tzinfo=None)
    client = Herbie(init_utc, model="hrrr", product="sfc", fxx=1, priority=["aws"])
    errors, datasets = [], []
    for pattern in (r":DSWRF:surface.*ave fcst", r":DSWRF:surface"):
        try:
            datasets = datasets_from_herbie(client, pattern)
            if datasets:
                break
        except Exception as exc:
            errors.append(f"{pattern}: {exc}")
    if not datasets:
        raise RuntimeError("Could not retrieve HRRR DSWRF: " + " | ".join(errors))
    ds, name = find_dswrf(datasets)
    raw, attrs = nearest_grid_value(ds, name)
    units = str(attrs.get("units", "")).strip().lower().replace(" ", "")
    long_name = str(attrs.get("long_name", "")).lower()
    if units in {"w/m^2", "wm**-2", "w m-2", "w/m2"}:
        value = raw
    elif units in {"j/m^2", "jm**-2", "j m-2", "j/m2"}:
        value = raw / 3600.0
    elif "watt" in long_name and ("flux" in long_name or "radiation" in long_name):
        value = raw
    else:
        raise RuntimeError(f"Unrecognized DSWRF units {units!r}; not converting an unknown quantity")
    return max(0.0, value)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--max-hours", type=int, default=4)
    parser.add_argument("--end-delay-hours", type=int, default=2)
    args = parser.parse_args()
    if args.path.exists():
        current = pd.read_csv(args.path, compression="gzip")
        current["timestamp_utc"] = pd.to_datetime(current["timestamp_utc"], utc=True)
    else:
        current = pd.DataFrame(columns=["timestamp_utc", "solar_intensity_W_m2", "solar_source"])
    end = pd.Timestamp(datetime.now(timezone.utc)).floor("h") - pd.Timedelta(hours=args.end_delay_hours)
    if current.empty:
        start = end - pd.Timedelta(hours=max(0, args.max_hours - 1))
    else:
        start = pd.to_datetime(current["timestamp_utc"], utc=True).max().floor("h") + pd.Timedelta(hours=1)
    hours = list(pd.date_range(start, end, freq="h"))[:max(0, args.max_hours)] if start <= end else []
    if not hours:
        print("No missing HRRR hours eligible for retrieval.")
        return
    print(f"Requesting {len(hours)} missing hours: {hours[0]} to {hours[-1]}")
    rows = []
    for ts in hours:
        val = fetch_hour(ts)
        rows.append({"timestamp_utc": ts, "solar_intensity_W_m2": val,
                     "solar_source": "NOAA HRRR DSWRF hourly; nearest Chelsea grid cell"})
        print(f"{ts.isoformat()} {val:.1f} W/m2")
    updated = pd.concat([current, pd.DataFrame(rows)], ignore_index=True).sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last")
    updated["timestamp_utc"] = pd.to_datetime(updated["timestamp_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    args.path.parent.mkdir(parents=True, exist_ok=True)
    updated.to_csv(args.path, index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.4f")
    manifest_path = args.path.parent.parent / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entry = manifest.get("datasets", {}).get("solar", {})
        entry["record_count"] = int(len(updated))
        stamp = pd.to_datetime(updated["timestamp_utc"], utc=True)
        entry["coverage_start_utc"] = stamp.min().strftime("%Y-%m-%dT%H:%M:%SZ")
        entry["coverage_end_utc"] = stamp.max().strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest["updated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Solar history now has {len(updated):,} hourly/end-point records")

if __name__ == "__main__":
    main()
