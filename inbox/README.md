# Data inbox

Drop new exports here to update the viewer:

1. On GitHub, open this folder and choose **Add file → Upload files**.
2. Drag in the Elitech CSV and the CPG WeatherExport CSV (either one, or several at once). File names do not matter.
3. Choose **Commit changes** directly to `main`.

The files are checked, merged and archived, then removed from this folder. Overlapping exports are fine: duplicate times are merged.

If a file is still here after the run, it was not imported. Open the **Actions** tab and the latest run to see why, then delete the file here.

After exporting from the logger, restart it straight away. At a 1-minute interval its memory lasts about 22 days, so aim for every two weeks.
