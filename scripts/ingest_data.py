#!/usr/bin/env python3
"""Incrementally ingest Elitech RC-5+ and CPG WeatherExport CSV files.

Usage:
  py scripts/ingest_data.py --elitech-dir "C:\\Chelsea\\Elitech" --cpg-file "C:\\Chelsea\\WeatherExport.csv"
  py scripts/ingest_data.py --elitech-dir "C:\\Chelsea\\Elitech" --cpg-file "C:\\Chelsea\\WeatherExport.csv" --push

Naive source timestamps are interpreted in America/Detroit. Ambiguous or nonexistent
DST wall-clock times are rejected rather than guessed.
"""
from __future__ import annotations
import argparse
import gzip
import hashlib
import json
import subprocess
from pathlib import Path
import pandas as pd

TZ = "America/Detroit"

def parse_local(values: pd.Series, fmt: str | None = None) -> pd.Series:
    parsed = pd.to_datetime(values, format=fmt, errors="raise")
    if parsed.dt.tz is not None:
        return parsed.dt.tz_convert("UTC")
    try:
        return parsed.dt.tz_localize(TZ, ambiguous="raise", nonexistent="raise").dt.tz_convert("UTC")
    except Exception as exc:
        raise ValueError(f"Ambiguous or invalid {TZ} timestamp; resolve it in the source before importing: {exc}") from exc

def read_elitech(path: Path) -> pd.DataFrame:
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    try:
        header = lines.index("Date,Time,Temperature")
    except ValueError as exc:
        raise ValueError(f"{path.name}: cannot find Elitech data header") from exc
    raw = pd.read_csv(path, skiprows=header, dtype={"Date": str, "Time": str})
    ts = parse_local(raw["Date"].str.strip() + " " + raw["Time"].str.strip(), "%y/%m/%d %H:%M:%S")
    return pd.DataFrame({
        "timestamp_utc": ts,
        "logger_temperature_F": pd.to_numeric(raw["Temperature"].astype(str).str.strip(), errors="coerce"),
        "logger_source_file": path.name
    }).dropna(subset=["timestamp_utc", "logger_temperature_F"])

def read_cpg(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path)
    if "timestamp_utc" in raw.columns:
        ts = pd.to_datetime(raw["timestamp_utc"], utc=True, errors="raise")
    elif "Date/Time" in raw.columns:
        ts = parse_local(raw["Date/Time"], "%m/%d/%Y %H:%M")
    else:
        raise ValueError(f"{path.name}: expected Date/Time or timestamp_utc")
    if "Ambient Temperature" not in raw.columns:
        raise ValueError(f"{path.name}: missing CPG Ambient Temperature channel")
    raw.insert(0, "timestamp_utc", ts)
    raw["Ambient Temperature"] = pd.to_numeric(raw["Ambient Temperature"], errors="coerce")
    return raw.dropna(subset=["timestamp_utc"])

def read_history(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, compression="gzip", parse_dates=["timestamp_utc"]) if path.exists() else pd.DataFrame()

def save_history(frame: pd.DataFrame, path: Path) -> pd.DataFrame:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = frame.sort_values("timestamp_utc").drop_duplicates("timestamp_utc", keep="last").reset_index(drop=True)
    frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    frame.to_csv(path, index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.4f")
    return frame

def archive_source(path: Path, destination: Path) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    target = destination / f"{path.stem}_{digest}{path.suffix}.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with target.open("wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
                gz.write(path.read_bytes())

def update_manifest(repo: Path) -> None:
    manifest_path = repo / "data/manifest.json"
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["updated_at_utc"] = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    for key in ("office", "cpg", "solar"):
        entry = manifest.get("datasets", {}).get(key, {})
        file_path = repo / entry.get("path", "")
        if not file_path.exists():
            continue
        df = pd.read_csv(file_path, compression="gzip")
        if df.empty or "timestamp_utc" not in df:
            continue
        stamps = pd.to_datetime(df["timestamp_utc"], utc=True, errors="coerce").dropna()
        entry["record_count"] = int(len(df))
        if len(stamps):
            entry["coverage_start_utc"] = stamps.min().strftime("%Y-%m-%dT%H:%M:%SZ")
            entry["coverage_end_utc"] = stamps.max().strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

def git_publish(repo: Path) -> None:
    def run(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    run("add", "data/")
    status = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--quiet"])
    if status.returncode == 0:
        print("No data changes to publish.")
        return
    run("commit", "-m", "Update environmental history")
    run("push", "origin", "main")

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, default=Path.cwd())
    parser.add_argument("--elitech-dir", type=Path)
    parser.add_argument("--elitech", type=Path, action="append", default=[])
    parser.add_argument("--cpg-file", type=Path)
    parser.add_argument("--push", action="store_true")
    args = parser.parse_args()
    repo = args.repo_dir.resolve()
    elitech_files = list(args.elitech)
    if args.elitech_dir:
        elitech_files.extend(sorted(args.elitech_dir.glob("EFI265110051-*.csv")))
    if not elitech_files and not args.cpg_file:
        parser.error("Supply --elitech-dir/--elitech and/or --cpg-file")

    if elitech_files:
        incoming = pd.concat([read_elitech(p) for p in elitech_files], ignore_index=True)
        old = read_history(repo / "data/office/history.csv.gz")
        combined = pd.concat([old, incoming], ignore_index=True) if not old.empty else incoming
        combined = save_history(combined, repo / "data/office/history.csv.gz")
        for p in elitech_files:
            archive_source(p, repo / "data/raw/elitech")
        print(f"Office history: {len(combined):,} unique records")

    if args.cpg_file:
        incoming = read_cpg(args.cpg_file)
        old = read_history(repo / "data/cpg/history.csv.gz")
        combined = pd.concat([old, incoming], ignore_index=True, sort=False) if not old.empty else incoming
        combined = save_history(combined, repo / "data/cpg/history.csv.gz")
        archive_source(args.cpg_file, repo / "data/raw/cpg")
        print(f"CPG history: {len(combined):,} unique records")

    update_manifest(repo)
    if args.push:
        git_publish(repo)
    print("Complete. Solar data is updated separately by GitHub Actions.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
