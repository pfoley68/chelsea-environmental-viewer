#!/usr/bin/env python3
"""Merge Elitech RC-5+ and CPG WeatherExport CSV files into the hosted history.

Normal use is the GitHub workflow, which imports whatever is in inbox/:
  python scripts/ingest_data.py --inbox inbox --push

Local use (from a clone of the repository):
  py scripts/ingest_data.py --elitech-dir C:\\Chelsea\\Elitech --cpg-file C:\\Chelsea\\WeatherExport.csv --push

Stored timestamps are UTC. Elitech files state their own UTC offset ("Time Base"), which
is used as written. CPG times are America/Detroit wall-clock times.
"""
from __future__ import annotations
import argparse, gzip, hashlib, io, json, os, re, subprocess, sys
from pathlib import Path
import pandas as pd

TZ = "America/Detroit"
LOGGER_SERIAL = "EFI265110051"  # Update this if the office logger is replaced.
# Longest source break that may be bridged when aligning to logger timestamps.
MAX_AMBIENT_GAP = pd.Timedelta(hours=1)
MAX_SOLAR_GAP = pd.Timedelta(hours=3)
PUSH_ATTEMPTS = 3

def parse_local(series: pd.Series, fmt: str | None = None) -> pd.Series:
    parsed = pd.to_datetime(series, format=fmt, errors="raise") if fmt else pd.to_datetime(series, errors="raise")
    if parsed.dt.tz is not None:
        return parsed.dt.tz_convert("UTC")
    try:
        # "infer" resolves the repeated autumn hour from the order of the rows, and
        # still raises if the file does not contain enough of that hour to be certain.
        return parsed.dt.tz_localize(TZ, ambiguous="infer", nonexistent="raise").dt.tz_convert("UTC")
    except Exception as exc:
        raise ValueError(f"A source timestamp is ambiguous or invalid in {TZ}: {exc}. Resolve the source timestamp before ingesting; no DST offset was guessed.") from exc

def check_not_future(ts: pd.Series, name: str) -> None:
    if len(ts) and ts.max() > pd.Timestamp.now(tz="UTC") + pd.Timedelta(hours=2):
        raise ValueError(f"{name}: contains times in the future ({ts.max()}); check the device clock")

def read_elitech(path: Path) -> pd.DataFrame:
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    try: header = lines.index("Date,Time,Temperature")
    except ValueError as exc: raise ValueError(f"{path.name}: could not find 'Date,Time,Temperature' header") from exc
    preamble = "\n".join(lines[:header])
    serial = re.search(r"Serial Number:\s*(\S+)", preamble)
    if serial and serial[1] != LOGGER_SERIAL:
        raise ValueError(f"{path.name}: is from logger {serial[1]}, not the office logger {LOGGER_SERIAL}")
    if "celsius" in preamble.lower():
        raise ValueError(f"{path.name}: is in Celsius; export it in Fahrenheit")
    raw = pd.read_csv(io.StringIO("\n".join(lines[header:])), dtype={"Date": str, "Time": str})
    stamps, fmt = raw["Date"].str.strip() + " " + raw["Time"].str.strip(), "%y/%m/%d %H:%M:%S"
    base = re.search(r"Time Base:\s*UTC(?:([+-])(\d{1,2}):?(\d{2}))?", preamble)
    if base:
        offset = pd.Timedelta(hours=int(base[2] or 0), minutes=int(base[3] or 0)) * (-1 if base[1] == "-" else 1)
        ts = (pd.to_datetime(stamps, format=fmt) - offset).dt.tz_localize("UTC")
    else:
        ts = parse_local(stamps, fmt)
    check_not_future(ts, path.name)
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
    check_not_future(ts, path.name)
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

    Values are never extrapolated beyond a source's coverage, and never interpolated
    across a break longer than the limits above, so missing data stays missing.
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

    def align_source(path: Path, value_column: str, max_gap: pd.Timedelta) -> pd.Series:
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
        aligned = expanded.interpolate(method="time", limit_area="inside").reindex(target_index)
        known = pd.Series(series.index, index=series.index)
        before = known.reindex(target_index, method="ffill")
        after = known.reindex(target_index, method="bfill")
        return aligned.where((after - before) <= max_gap)

    ambient = align_source(cpg_path, "Ambient Temperature", MAX_AMBIENT_GAP)
    solar = align_source(solar_path, "solar_intensity_W_m2", MAX_SOLAR_GAP)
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
    if any(gzip.decompress(p.read_bytes()) == payload for p in destination.glob("*.gz")): return
    digest = hashlib.sha256(payload).hexdigest()[:12]
    target = destination / f"{path.stem}_{digest}{path.suffix}.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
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

def merge_history(new: pd.DataFrame, path: Path) -> tuple[int, int]:
    """Merge new records into a history file; return (records added, total records)."""
    old = load_history(path)
    combined = pd.concat([old, new], ignore_index=True, sort=False) if not old.empty else new
    combined = combined.sort_values("timestamp_utc", kind="stable").drop_duplicates("timestamp_utc", keep="last")
    save_history(combined, path)
    return len(combined) - len(old), len(combined)

def classify(path: Path) -> str:
    """Identify an export by its contents, so the file name does not matter."""
    if path.suffix.lower() != ".csv":
        raise ValueError(f"{path.name}: is not a CSV file")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if "Date,Time,Temperature" in text.splitlines(): return "elitech"
    first = text.split("\n", 1)[0]
    if "Date/Time" in first and "Ambient Temperature" in first: return "cpg"
    raise ValueError(f"{path.name}: is not a recognized Elitech or CPG WeatherExport file")

def ingest(repo: Path, files: list[tuple[Path, str | None]]) -> tuple[list[Path], list[str]]:
    """Import each file independently. Return the imported files and the problems found."""
    done, problems, report = [], [], []
    for path, kind in files:
        try:
            kind = kind or classify(path)
            frame = read_elitech(path) if kind == "elitech" else read_cpg(path)
            if frame.empty: raise ValueError(f"{path.name}: contains no readings")
        except Exception as exc:
            message = str(exc) if path.name in str(exc) else f"{path.name}: {exc}"
            problems.append(message); report.append(f"- NOT IMPORTED: {message}")
            continue
        name = "office" if kind == "elitech" else "cpg"
        added, total = merge_history(frame, repo / f"data/{name}/history.csv.gz")
        archive_source(path, repo / "data/raw" / kind)
        first, last = (t.tz_convert(TZ).strftime("%b %d %Y %H:%M") for t in (frame.timestamp_utc.min(), frame.timestamp_utc.max()))
        report.append(f"- {path.name}: {name} data {first} to {last}; {added:,} new records, {total:,} in total")
        done.append(path)
    if done:
        rebuild_office_view(repo)
        update_manifest(repo)
    print("\n".join(report))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write("### Data import\n" + "\n".join(report) + "\n")
    return done, problems

def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, text=True, capture_output=True)

def sync_with_github(repo: Path) -> None:
    """Start from the newest main. Refuse to run if that could disturb local work."""
    if git(repo, "branch", "--show-current").stdout.strip() != "main":
        raise SystemExit("--push needs the main branch checked out.")
    if git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise SystemExit("There are uncommitted changes in this clone. Commit or discard them, then try again.")
    git(repo, "fetch", "origin", "main")
    if git(repo, "rev-list", "origin/main..HEAD").stdout.strip():
        raise SystemExit("This clone has commits that are not on GitHub. Push or remove them, then try again.")
    git(repo, "merge", "--ff-only", "origin/main")

def list_inbox(inbox: Path) -> list[Path]:
    return sorted(p for p in inbox.rglob("*") if p.is_file() and p.name not in ("README.md", ".gitkeep"))

def run_once(repo: Path, args: argparse.Namespace) -> tuple[dict[Path, bytes], list[str]]:
    files: list[tuple[Path, str | None]] = [(p, "elitech") for p in args.elitech]
    if args.elitech_dir: files += [(p, "elitech") for p in sorted(args.elitech_dir.glob(f"{LOGGER_SERIAL}-*.csv"))]
    if args.cpg_file: files.append((args.cpg_file, "cpg"))
    inbox_files = list_inbox(args.inbox) if args.inbox else []
    files += [(p, None) for p in inbox_files]
    if not files:
        print("No files to import."); return {}, []
    done, problems = ingest(repo, files)
    # Imported inbox files are removed; data/raw keeps the original. Others stay put.
    removed = {p: p.read_bytes() for p in done if p in inbox_files}
    for p in removed: p.unlink()
    return removed, problems

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-dir", type=Path, default=Path.cwd())
    ap.add_argument("--inbox", type=Path, help="Import every file in this folder, then remove the imported ones")
    ap.add_argument("--elitech-dir", type=Path)
    ap.add_argument("--elitech", type=Path, action="append", default=[])
    ap.add_argument("--cpg-file", type=Path)
    ap.add_argument("--push", action="store_true", help="Get the latest data from GitHub first, then commit and push the result")
    args = ap.parse_args()
    if not (args.inbox or args.elitech_dir or args.elitech or args.cpg_file):
        ap.error("Supply --inbox, --elitech-dir/--elitech and/or --cpg-file")
    repo = args.repo_dir.resolve()
    if not args.push:
        _, problems = run_once(repo, args)
    else:
        for attempt in range(1, PUSH_ATTEMPTS + 1):
            sync_with_github(repo)
            removed, problems = run_once(repo, args)
            git(repo, "add", "-A", "data", *(["inbox"] if (repo / "inbox").exists() and args.inbox else []))
            if git(repo, "diff", "--cached", "--quiet", check=False).returncode == 0:
                print("No data changes to publish."); break
            git(repo, "commit", "-m", "Update environmental history")
            pushed = git(repo, "push", "origin", "main", check=False)
            if pushed.returncode == 0:
                print("Published to GitHub."); break
            # Someone else published meanwhile. sync_with_github() proved this commit is the
            # only local one, so drop it and redo the merge on top of the newer data.
            git(repo, "reset", "--hard", "HEAD~1")
            for path, payload in removed.items():
                path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(payload)
            if attempt == PUSH_ATTEMPTS:
                raise SystemExit(f"Could not push to GitHub; nothing was published.\n{pushed.stderr}")
    if problems:
        print("\nSome files were not imported:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__": raise SystemExit(main())
