# Chelsea Environmental Viewer

A browser-based environmental monitoring and visualization app for the Chelsea, Michigan area. It combines indoor Elitech RC-5+ temperature logging, CPG weather-station measurements, and NOAA HRRR solar radiation in synchronized, interactive weekly time-series graphs.

## Live site

After GitHub Pages is enabled for this repository, the app is served from `https://pfoley68.github.io/chelsea-environmental-viewer/`.

## Viewer features

The hosted viewer is based on the proven V2.0.3 weekly viewer and is currently at **V2.3**. It retains weekly calendar navigation, synchronized cursor readouts, selectable channels, office-hour shading, right-click drag zoom, horizontal pan, and independently resizable graph panels. Data is fetched automatically from `data/manifest.json`; the browser does not need GitHub credentials or local CSV file selection.

## Optional office setpoint overlay

The upper graph includes a user-selectable office-temperature target. It defaults to **68°F** and is initially hidden until **Show office setpoint** is checked. Enter a different target in the adjacent °F field. The graph draws a red horizontal reference line and neutral gray shading between the target and the measured office-temperature trace, above or below the target. The overlay affects only the visualization, not the source data. Each browser remembers its own target value and visibility preference locally.

The office setpoint control is located at the top of the left sidebar, above the channel groups. It combines the enable checkbox and editable °F target in one compact control; the default target is 68°F. The setpoint reference line and data cursor use slim strokes to stay visually subordinate to the temperature traces.

## Data sources and handling

- **Office temperature:** Elitech RC-5+ exports. Multiple export files are combined, sorted, and deduplicated by timestamp.
- **Ambient temperature:** the CPG WeatherExport field `Ambient Temperature` is the station ambient source. It is aligned to office logger timestamps by interpolation between adjacent CPG observations. The legacy NOAA airport-temperature lookup is not used.
- **Solar intensity:** NOAA HRRR DSWRF downward shortwave radiation. The currently seeded history retains the values from the existing processed HRRR dataset. The scheduled updater requests only missing recent hours; it does not rerun the full historical backfill.
- **Timestamps:** canonical data is stored in UTC. Source wall-clock timestamps are interpreted in `America/Detroit`. The viewer displays time in the browser's local timezone; for the intended Chelsea setup this should be `America/Detroit`.
- **Retention:** all history is retained. New data is appended and duplicate timestamps are reconciled; no rolling deletion is configured.

The public repository makes the viewer and all published environmental datasets publicly downloadable. Do not add personal, security-sensitive, or otherwise private data.

## Repository layout

```text
index.html
 data/
   manifest.json
   office/history.csv.gz
   cpg/history.csv.gz
   solar/history.csv.gz
   raw/                      # immutable source export snapshots added by ingestion
 scripts/
   ingest_data.py            # local Windows ingestion utility
   update_solar.py           # incremental HRRR solar updater
 requirements-ingest.txt
 requirements-solar.txt
 .github/workflows/update-solar.yml
```

The `.csv.gz` files are gzip-compressed CSVs. The browser decompresses them using the standard `DecompressionStream` API.

## Initial data coverage

The initial public datasets contain 31,108 Elitech office records (November 23–December 18, 2026), 7,995 CPG weather-station records (November 22–December 20, 2026), and the existing processed HRRR solar history corresponding to the office logger period.

## GitHub Pages setup

In the repository, open **Settings → Pages**. Choose **Deploy from a branch**, select `main` and `/ (root)`, then save. The app will be available at the Live site URL above once GitHub finishes publishing.

## Local CSV ingestion (Windows)

1. Clone this repository and install Python 3.11 or newer.
2. Install the local ingestion dependencies:

   ```powershell
   py -m pip install -r requirements-ingest.txt
   ```

3. Export your Elitech CSV files and the CPG WeatherExport CSV.
4. Run the utility from the cloned repository folder:

   ```powershell
   py scripts/ingest_data.py --elitech-dir "C:\\path\\to\\ElitechExports" --cpg-file "C:\\path\\to\\WeatherExport.csv" --push
   ```

   `--push` commits and pushes validated data to `main` using your local Git authentication. Omit it to validate and stage the updated local data without publishing.

The utility preserves immutable compressed copies of each input export under `data/raw/`, appends records to the canonical office and CPG histories, deduplicates by UTC timestamp, and never modifies the solar history.

## Solar update

The GitHub Actions workflow runs hourly and retrieves only eligible missing HRRR hours. If several hours were missed, it catches up a limited number per run. It requires no secret credentials; source availability can still delay or prevent a run. The workflow can also be started manually from the Actions tab.

For local/manual execution, install `requirements-solar.txt` and run:

```powershell
py scripts/update_solar.py --max-hours 4
```

## Provenance notes

HRRR solar is model-derived shortwave radiation, not a direct pyranometer observation. The initial solar seed came from the existing processed data and retains its original interpolated time series. Subsequent updates are hourly HRRR samples. Source labels are included in the solar dataset.