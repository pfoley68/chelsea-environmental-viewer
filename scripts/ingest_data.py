#!/usr/bin/env python3
"""Incrementally ingest Elitech RC-5+ and CPG WeatherExport CSV files.

Usage (from a local clone of the repository):
  py scripts/ingest_data.py --elitech-dir C:\\Chelsea\\Elitech --cpg-file C:\\Chelsea\\WeatherExport.csv
  py scripts/ingest_data.py --elitech-dir C:\\Chelsea\\Elitech --cpg-file C:\\Chelsea\\WeatherExport.csv --push

Stored timestamps are UTC. Naive source timestamps are interpreted as America/Detroit.
Ambiguous/nonexistent DST wall-clock times are rejected instead of silently guessed.
"""
from __future__ import annotations
import argparse, hashlib, json, subprocess
from pathlib import Path
import pandas as pd

TZ = "America/Detroit"

def parse_local(series: pd.Series, fmt: str | None = None) -> pd.Series:
    parsed = pd.to_datetime(series, format=fmt, errors="raise") if fmt else pd.to_datetime(series, errors="raise")
    if parsed.dt.tz is not None:
        return parsed.dt.tz_convert("UTC")
    try:
        return parsed.dt.tz_localize(TZ, ambiguous="raise", nonexistent="raise").dt.tz_convert("UTC")
    except Exception as exc:
        raise ValueError(f"A source timestamp is ambiguous or invalid in {TZ}: {exc}. Resolve the source timestamp before ingesting; no DST offset was guessed.") from exc

def read_elitech(path: Path) -> pd.DataFrame:
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    try: header = lines.index("Date,Time,Temperature")
    except ValueError as exc: raise ValueError(f"{path.name}: could not find 'Date,Time,Temperature' header") from exc
    raw = pd.read_csv(path, skiprows=header, dtype={"Date": str, "Time": str})
    ts = parse_local(raw["Date"].str.strip() + " " + raw["Time"].str.strip(), "%y/%m/%d %H:%M:%S")
    out = pd.DataFrame({"timestamp_utc": ts, "logger_temperature_F": pd.to_numeric(raw["Temperature"].astype(str).str.strip(), errors="coerce"), "logger_source_file": path.name})
    return out.dropna(subset=["timestamp_utc", "logger_temperature_F"])

def read_cpg(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path)
    if "timestamp_utc" in raw.columns:
        ts = pd.to_datetime(raw["timestamp_utc"], utc=True, errors="raise")
    elif "Date/Time" in raw.columns:
        ts = parse_local(raw["Date/Time"], "%m/%d/%Y %H:%M")
    else:
        raise ValueError(f"{path.name}: expected Date/Time or timestamp_utc column")
    raw.insert(0, "timestamp_utc", ts)
    if "Ambient Temperature" not in raw.columns:
        raise ValueError(f"{path.name}: missing CPG 'Ambient Temperature' field")
    raw["Ambient Temperature"] = pd.to_numeric(raw["Ambient Temperature"], errors="coerce")
    return raw.dropna(subset=["timestamp_utc"])

def load_history(path: Path) -> pd.DataFrame:
    if not path.exists(): return pd.DataFrame()
    return pd.read_csv(path, compression="gzip", parse_dates=["timestamp_utc"]) 

def save_history(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df = df.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last")
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    df.to_csv(path, index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.4f")

def rebuild_office_view(repo: Path) -> None:
    """Build the viewer's upper-graph series from Elitech, CPG ambient, and HRRR.

    Interpolation is restricted to the source coverage interval: no ambient or solar
    values are extrapolated beyond observations in their respective source histories.
    """
    office_path = repo / "data/office/history.csv.gz"
    cpg_path = repo / "data/cpg/history.csv.gz"
    solar_path = repo / "data/solar/history.csv.gz"
    office = load_history(office_path)
    if office.empty:
        return
    office["timestamp_utc"] = pd.to_datetime(office["timestamp_utc"], utc=True)
    office = office.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last")
    target_index = pd.DatetimeIndex(office["timestamp_utc"])

    def align_source(path: Path, value_column: str) -> pd.Series:
        if not path.exists():
            return pd.Series(index=target_index, dtype="float64")
        source = load_history(path)
        if source.empty or value_column not in source.columns:
            return pd.Series(index=target_index, dtype="float64")
        source["timestamp_utc"] = pd.to_datetime(source["timestamp_utc"], utc=True)
        source[value_column] = pd.to_numeric(source[value_column], errors="coerce")
        source = source.dropna(subset=["timestamp_utc", value_column]).sort_values("timestamp_utc")
        source = source.drop_duplicates("timestamp_utc", keep="last")
        if source.empty:
            return pd.Series(index=target_index, dtype="float64")
        series = pd.Series(source[value_column].to_numpy(), index=pd.DatetimeIndex(source["timestamp_utc"]))
        expanded = series.reindex(series.index.union(target_index)).sort_index()
        return expanded.interpolate(method="time", limit_area="inside").reindex(target_index)

    ambient = align_source(cpg_path, "Ambient Temperature")
    solar = align_source(solar_path, "solar_intensity_W_m2")
    office["ambient_temperature_F"] = ambient.to_numpy()
    office["ambient_source"] = pd.Series(
        ["CPG station Ambient Temperature (interpolated to logger timestamps)" if pd.notna(v) else "" for v in ambient],
        index=office.index,
    )
    office["solar_intensity_W_m2"] = solar.to_numpy()
    office["solar_source"] = ["NOAA HRRR DSWRF (aligned to logger timestamps)" if pd.notna(v) else "" for v in solar]
    save_history(office, office_path)

def archive_source(path: Path, destination: Path) -> None:
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()[:12]
    target = destination / f"{path.stem}_{digest}{path.suffix}.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        import gzip
        with target.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz: gz.write(payload)

def update_manifest(repo: Path) -> None:
    manifest_path = repo / "data/manifest.json"
    if not manifest_path.exists(): return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["updated_at_utc"] = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    for key in ("office", "cpg", "solar"):
        item = manifest.get("datasets", {}).get(key, {})
        path = repo / item.get("path", "")
        if not path.exists(): continue
        frame = pd.read_csv(path, compression="gzip")
        if "timestamp_utc" not in frame.columns or frame.empty: continue
        stamps = pd.to_datetime(frame["timestamp_utc"], utc=True, errors="coerce").dropna()
        item["record_count"] = int(len(frame))
        if len(stamps):
            item["coverage_start_utc"] = stamps.min().strftime("%Y-%m-%dT%H:%M:%SZ")
            item["coverage_end_utc"] = stamps.max().strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

def git_push(repo: Path) -> None:
    def run(args): subprocess.run(["git", "-C", str(repo), *args], check=True)
    run(["add", "data/"])
    changed = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--quiet"]).returncode != 0
    if not changed:
        print("No data changes to publish."); return
    run(["commit", "-m", "Update environmental history"])
    run(["push", "origin", "main"])

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-dir", type=Path, default=Path.cwd())
    ap.add_argument("--elitech-dir", type=Path)
    ap.add_argument("--elitech", type=Path, action="append", default=[])
    ap.add_argument("--cpg-file", type=Path)
    ap.add_argument("--push", action="store_true", help="Commit and push data/ after validation")
    args = ap.parse_args()
    repo = args.repo_dir.resolve()
    office_path = repo / "data/office/history.csv.gz"
    cpg_path = repo / "data/cpg/history.csv.gz"
    elitech_files = list(args.elitech)
    if args.elitech_dir: elitech_files.extend(sorted(args.elitech_dir.glob("EFI265110051-*.csv")))
    if elitech_files:
        new = pd.concat([read_elitech(p) for p in elitech_files], ignore_index=True)
        old = load_history(office_path)
        combined = pd.concat([old, new], ignore_index=True) if not old.empty else new
        combined = combined.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last")
        save_history(combined, office_path)
        for p in elitech_files: archive_source(p, repo / "data/raw/elitech")
        print(f"Office history: {len(combined):,} records after deduplication")
    if args.cpg_file:
        new = read_cpg(args.cpg_file)
        old = load_history(cpg_path)
        combined = pd.concat([old, new], ignore_index=True, sort=False) if not old.empty else new
        combined = combined.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last")
        save_history(combined, cpg_path)
        archive_source(args.cpg_file, repo / "data/raw/cpg")
        print(f"CPG history: {len(combined):,} records after deduplication")
    if not elitech_files and not args.cpg_file:
        ap.error("Supply --elitech-dir/--elitech and/or --cpg-file")
    # Rebuild the primary viewer timeline after either input source changes.
    rebuild_office_view(repo)
    update_manifest(repo)
    if args.push: git_push(repo)
    print("Done. Solar history is maintained by the separate scheduled updater.")
    return 0

if __name__ == "__main__": raise SystemExit(main())