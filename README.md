# Chelsea Environmental Viewer

A browser-based environmental monitoring and visualization app for the Chelsea, Michigan area. It combines indoor Elitech RC-5+ temperature logging, CPG weather-station measurements, and NOAA HRRR solar radiation in synchronized, interactive weekly time-series graphs.

## Live site

After GitHub Pages is enabled for this repository, the app is served from https://pfoley68.github.io/chelsea-environmental-viewer/.

## Viewer

The hosted viewer is based on the proven V2.0.3 weekly viewer. It retains weekly navigation, synchronized cursor readouts, selectable channels, office-hour shading, right-click drag zoom, horizontal pan, and independently resizable graph panels. The viewer is loaded from a compressed application bundle at app/viewer.html.gz and retrieves data using data/manifest.json.

## Data sources and handling

- **Office temperature:** Elitech RC-5+ exports. Multiple exports are combined, sorted, and deduplicated by timestamp.
- **Ambient temperature:** the CPG WeatherExport field Ambient Temperature is the station ambient source. It is aligned to the office logger timestamps by interpolation between adjacent CPG observations. NOAA airport-temperature retrieval is not used.
- **Solar intensity:** NOAA HRRR DSWRF downward shortwave radiation. The historical seed is taken from the existing processed HRRR dataset. The scheduled updater retrieves only missing recent hours; it does not repeat the historical backfill.
- **Time:** data is stored in UTC. Naive source timestamps are interpreted in America/Detroit. The browser displays its local time; use America/Detroit on the viewing device for Chelsea local time.
- **Retention:** complete history is retained. New records are appended and duplicates reconciled; no rolling deletion is configured.

The repository is public. The viewer and all published environmental data are publicly downloadable.

## Repository layout

```
index.html
app/viewer.html.gz
data/
  manifest.json
  office/history.csv.gz
  cpg/history.csv.gz
  solar/history.csv.gz
  raw/                  # immutable source export snapshots
scripts/
  ingest_data.py        # local Windows ingestion utility
  update_solar.py       # incremental HRRR solar updater
.github/workflows/
  update-solar.yml
requirements-ingest.txt
requirements-solar.txt
```

The .csv.gz datasets are gzip-compressed CSVs. The browser decompresses them using the standard DecompressionStream API.

## Initial data setup

The initial canonical histories are provided as a separate data bundle. Extract its data/ folder into the repository root before enabling GitHub Pages. Then commit and push the data folder. The initial seed contains 31,108 Elitech office records (November 23–December 18, 2026), 7,995 CPG weather records (November 22–December 20, 2026), and 609 hourly/end-point samples from the existing processed HRRR solar history. The initial seed does not redownload HRRR history.

## GitHub Pages setup

Open **Settings → Pages**. Choose **Deploy from a branch**, select main and /(root), then save. Once the initial data bundle has been committed, the app is available at the Live site URL above.

## Local CSV ingestion (Windows)

1. Clone this repository and install Python 3.11 or newer.
2. Install the local ingestion dependencies:

   ```powershell
   py -m pip install -r requirements-ingest.txt
   ```

3. Export the Elitech CSV files and CPG WeatherExport CSV.
4. Run the utility from the cloned repository folder:

   ```powershell
   py scripts/ingest_data.py --elitech-dir "C:\\path\\to\\ElitechExports" --cpg-file "C:\\path\\to\\WeatherExport.csv" --push
   ```

   The --push option commits and pushes validated changes to main using your local Git authentication. Omit it to update the local data without publishing.

The utility preserves compressed copies of each new input export under data/raw/, appends records to the canonical office and CPG histories, deduplicates by UTC timestamp, and does not modify the solar history.

## Solar update

The GitHub Actions workflow runs hourly and retrieves only eligible missing HRRR hours. Each run catches up a limited number of hours. It requires no secret credentials; source availability can still delay or prevent a run. The workflow can also be started manually from the Actions tab.

For local/manual execution, install requirements-solar.txt and run:

```powershell
py scripts/update_solar.py --max-hours 4
```

HRRR solar is model-derived shortwave radiation, not a direct pyranometer observation. Initial history is derived from the already-processed HRRR data; new scheduled samples are hourly.
