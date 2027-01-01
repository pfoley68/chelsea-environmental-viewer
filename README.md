# Chelsea Environmental Viewer

A browser-based environmental monitoring and visualization app for the Chelsea, Michigan area. It combines indoor Elitech RC-5+ temperature logging, CPG weather-station measurements, and NOAA HRRR solar radiation in synchronized, interactive weekly time-series graphs.

## Live site

After GitHub Pages is enabled for this repository, the app is served from `https://pfoley68.github.io/chelsea-environmental-viewer/`.

## Viewer features

The hosted viewer is based on the proven V2.0.3 weekly viewer and is currently at **V2.4**. It retains weekly calendar navigation, synchronized cursor readouts, selectable channels, office-hour shading, right-click drag zoom, horizontal pan, and independently resizable graph panels. Data is fetched automatically from `data/manifest.json`; the browser does not need GitHub credentials or local CSV file selection.

## Optional office setpoint overlay

The upper graph includes a user-selectable office-temperature target. It defaults to **68°F** and is initially hidden until **Show office setpoint** is checked. Enter a different target in the adjacent °F field. The graph draws a red horizontal reference line and neutral gray shading between the target and the measured office-temperature trace, above or below the target. The overlay affects only the visualization, not the source data. Each browser remembers its own target value and visibility preference locally.

The office setpoint control is located at the top of the left sidebar, above the channel groups. It combines the enable checkbox and editable °F target in one compact control; the default target is 68°F. The setpoint reference line and data cursor use slim strokes to stay visually subordinate to the temperature traces.

## Data sources and handling

- **Office temperature:** Elitech RC-5+ exports. Multiple export files are combined, sorted, and deduplicated by timestamp.
- **Ambient temperature:** the CPG WeatherExport field `Ambient Temperature` is the station ambient source. It is aligned to office logger timestamps by interpolation between adjacent CPG observations. The legacy NOAA airport-temperature lookup is not used.
- **Solar intensity:** NOAA HRRR DSWRF downward shortwave radiation. The currently seeded history retains the values from the existing processed HRRR dataset. The daily updater requests only missing recent hours; it does not rerun the full historical backfill.
- **Timestamps:** canonical data is stored in UTC. Elitech files state their own UTC offset (`Time Base`), which is used as written. CPG times are interpreted as `America/Detroit` wall-clock time, including daylight saving. The viewer displays time in the browser's local timezone; for the intended Chelsea setup this should be `America/Detroit`.
- **Retention:** all history is retained. New data is appended and duplicate timestamps are reconciled; no rolling deletion is configured.

The public repository makes the viewer and all published environmental datasets publicly downloadable. Do not add personal, security-sensitive, or otherwise private data.

## Repository layout

```text
index.html                  # loads app/viewer.html
app/viewer.html             # the viewer; edit this directly
inbox/                      # upload new exports here
data/
  manifest.json
  office/history.csv.gz
  cpg/history.csv.gz
  solar/history.csv.gz
  raw/                      # source export snapshots added by ingestion
scripts/
  ingest_data.py            # merges exports into the history
  update_solar.py           # incremental HRRR solar updater
requirements-ingest.txt
requirements-solar.txt
.github/workflows/update-data.yml
```

Missing data is left blank: the viewer breaks its lines wherever samples are missing, and ambient or solar values are not interpolated across long breaks in their source.

The `.csv.gz` files are gzip-compressed CSVs. The browser decompresses them using the standard `DecompressionStream` API.

## Initial data coverage

The initial public datasets contain 31,108 Elitech office records (November 23–December 18, 2026), 7,995 CPG weather-station records (November 22–December 20, 2026), and the existing processed HRRR solar history corresponding to the office logger period.

## GitHub Pages setup

In the repository, open **Settings → Pages**. Choose **Deploy from a branch**, select `main` and `/ (root)`, then save. The app will be available at the Live site URL above once GitHub finishes publishing.

## Updating the data

1. Export the Elitech CSV, then restart the logger straight away. Export the CPG WeatherExport CSV.
2. On GitHub, open the `inbox` folder, choose **Add file → Upload files**, and commit to `main`.

The **Update environmental data** workflow then merges the files, archives the originals under `data/raw/`, empties the inbox and publishes. A file it cannot import stays in the inbox and the run is marked failed, with the reason in the run's log; other files are still imported. At a 1-minute interval the logger's memory lasts about 22 days, so every two weeks is a good rhythm.

The same workflow runs daily to fetch missing HRRR solar hours. An hour that is unavailable is skipped and retried for 14 days. It needs no secret credentials and can be started manually from the Actions tab.

### Running locally instead (optional)

From a clone of this repository, with Python 3.11 or newer:

```powershell
py -m pip install -r requirements-ingest.txt
py scripts/ingest_data.py --elitech-dir "C:\path\to\ElitechExports" --cpg-file "C:\path\to\WeatherExport.csv" --push
```

`--push` gets the latest data from GitHub, merges, commits and pushes. Omit it to update only the local files. For solar, install `requirements-solar.txt` and run `py scripts/update_solar.py`.

## Provenance notes

HRRR solar is model-derived shortwave radiation, not a direct pyranometer observation. The initial solar seed came from the existing processed data and retains its original interpolated time series. Subsequent updates are hourly HRRR samples. Source labels are included in the solar dataset.