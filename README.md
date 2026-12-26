# Max Graph Maker

A Streamlit app for building chart graphics for on-air weather segments, exported as transparent PNGs for import into Max.

## Features

- Start from the gallery: pick a **chart type** (Bars, Lines, Range bars or Daily climate band), then its **data**: your own table, or a station recipe that builds the table from ACIS. The editor has your data and import options on the left, the preview and the table in the middle, and the settings in tabs on the right (Chart, Colors, Labels, Axes, Grid)
- Enter data in the table, paste cells straight from Excel/Google Sheets, or import a CSV/Excel file (first column = labels, next 1–2 columns = numbers)
- Bar or line charts with one or two series, any number of highlighted points, and optional data labels, which can sit past the end of each bar or inside it (in White or WI Navy, whichever reads better on the bar)
- Station recipes (the "Station:" choices under Data) that can pull a station's full daily history from ACIS (the official NWS data behind xmACIS and NOWData) and are styled after IEM's autoplots:
  - **Running Total vs Normal** (like #172): season-to-date rain or snow against normal, with the range of all years and the highest/lowest years. A season can start on Jan 1, Jul 1 (snow), Oct 1 (water year) or a meteorological season start (Mar 1, Jun 1, Sep 1, Dec 1)
  - **Climo Band** (like #113, "Daily Climatology"; the Daily climate band chart type): daily highs and lows over warm/cool record bands and the normal range, for a month or a full year, with new and tied records marked and counted. The record bands can be turned off (keeping the normal range and the record lines), each band has its own opacity, the record lines have a thickness, and the date labels can be spaced as you like and shown as 4/1
  - **Year Ranking** (like #107 / #189): every year on record, by year or sorted, with one year highlighted and ranked (e.g. "5th wettest of 133 years"), an average line and an optional trend line
  - **Range Bars** (like #10): floating bars from a start to an end, with an optional light track behind them, labels on the line or above the bar, a Normal tick and up to five dots for recent years (one color or a color per year, from the palette and its tints and shades). Two station recipes: **freeze seasons** (the last spring and first fall low at or below a threshold, 32° by default, the NWS definition of a freeze, for every year) and **monthly totals vs normal** (each month's least and most rain or snow, the normal, and the last few years). A color key shows under the preview but isn't part of the PNG
- Horizontal bars for Bar charts and Year Ranking, suited to sorted top-N lists and named rows (cities, event types)
- Import the data behind any IEM autoplot by pasting the autoplot's page link
- Number formatting: decimal places, prefix/suffix units (e.g. `°`, `%`, `"`), thousands separators
- Canvas size presets for on-air panels: **Partial screen** (1352 × 648), **Narrow partial** (1120 × 648) and **Full screen** (1744 × 648). The app opens at Full screen, with value labels sized like the on-air bar charts. Range bars shrink their own labels to fit between rows
- Control over size, colors, gridlines, axis interval and label rotation
- On-air style options for bars and lines: a **Look** shortcut (Chart tab; Clean hides the Y axis and gridlines and shows values on the chart, and each is still its own control), **Show Y axis labels** (Axes tab), **Two-line labels** ("2 AM" as 2 over AM), a **Note at top left** (Labels tab; its own row above the plot), and the navy strip under **All labels**, **None** or **Only chosen labels** (Axes tab)
- Optional fixed value-axis range (Y minimum and maximum, blank for automatic), e.g. 0 to 100 so percent bars compare from graphic to graphic
- X axis labels fit themselves: long names wrap onto two lines, names that still don't fit shrink, and years or numbers are skipped evenly (highlighted bars always keep their label)
- Colors follow the Weather Impact 2.0 palette (`palette.py`), chosen by clicking color chiclets:
  - **Text and axes** (including data labels and call-outs): always WI Navy, for Max's white backgrounds. Vertical charts put their X axis labels in white on a WI Navy strip (under Axes: all labels, none, or only the labels you choose on bar and line charts)
  - **Bars, lines and markers:** WI Navy, Highlight Blue, Breaking Red (for Weather Impact Alert states), Blue, Yellow, Green, Coral or Gray (no White, which would vanish on Max's white background)
  - **Bar gradients:** Navy, Highlight Blue and Red, for Bar charts, Year Ranking and Range Bars; the stronger color is at the bar's end
  - **Gridlines:** WI Navy or Gray (White would vanish on Max's white background)
  - **Shaded bands** (record and normal ranges, above/below-normal fills) keep their own color pickers for now
  - Older project files with other colors load with each one changed to the closest palette color
- No titles or legends: those are added in Max
- **Legend** for the daily climate band, range bars, running total, year ranking and two-series bars and lines: shown under the preview at the chart's scale and downloaded as its own transparent PNG (**Download legend PNG**). It is sized to its content, wraps onto more rows when it is wider than the canvas, and each entry's wording can be changed in the Labels tab
- **What would this look like in a Max graphic?** (checkbox under the preview): a sample 1920 × 1080 frame with the chart on its white panel and the legend in its bar, on the blue backplate under a SAMPLE PREVIEW banner, for checking size and spacing (not exported). The backplate and logo in `assets/` are cut from stills of finished graphics. The legend defaults match the legend bar on those graphics (capitals, about 22 px tall), with an **All capitals** option
- **Video (MP4)** (expander under the preview): the chart revealing on as an H.264 MP4 at 29.97 fps on solid white, the size of the chart's panel in Max, ending the moment the chart is complete (no hold). Reveals: bars **Grow** (staggered left to right with the highlighted bar last, or together; value labels count up), year ranking **Grow** (bars and dots rise one after another with the highlighted year last, a line draws on; the average, trend and call-out come in at the end), the daily climate band **Build** (the normal and record bands and record lines wipe in, then the daily highs and lows draw on, bringing the new-record dots, and the call-out fades in last), range bars **Grow** (each bar runs from its start to its end, row by row with the highlighted row last, then the Normal ticks and year dots pop in), lines and the running total **Draw on**, and a left-to-right **Wipe** for every chart. The running total gets a dot riding the line's tip and a fixed top-left counter (date, running total, average) that can show smooth or real day-by-day values. Frames are drawn by the same renderers as the PNG and encoded with ffmpeg (bundled via `imageio-ffmpeg`, or one on the PATH)
- Download the chart as a transparent PNG (the **Download PNG** button in the top bar)
- Save and reload your data and settings as a project (JSON) file (**Save project** in the top bar; open one from the gallery)

## Data sources

**ACIS** (Applied Climate Information System, [data.rcc-acis.org](https://data.rcc-acis.org/)) for the presets: the official NWS station data behind xmACIS, NOWData and the NWS Climate Almanac.

- **Presets:** for any state, the app lists the threaded "Area" stations (a city's long-term record, e.g. Columbus Area since 1878) first, then stations still reporting with at least 30 years of data. It downloads the station's full daily record in one request and works out running totals, normals, daily records and yearly rankings itself.
- **Normals:** two choices.
  - **NCEI 1991–2020** (the default) uses NCEI's official 1991–2020 daily normals from ACIS, the same ones the NWS climate reports use.
  - **Full record** uses averages over the station's whole history, as IEM's #113 does.
  - If the official normals can't be had, nothing is drawn with unofficial numbers. The app explains why and offers the station's own 1991–2020 averages instead, labeled as "not official NCEI normals".
- **If ACIS is down:** the app offers the **Iowa Environmental Mesonet (IEM)**, Iowa State University ([mesonet.agron.iastate.edu](https://mesonet.agron.iastate.edu/)), which has the same station records but can differ slightly from the official numbers. Charts made from it say "IEM (unofficial)" in their source note.
- **Official numbers:** when you need them, paste or import data from xmACIS, NOWData or another source instead. The table accepts `T` (trace) and `M` (missing), and drops summary rows like "Sum" and "Mean". A Rank column (xmACIS's, whether it's numbers or dashes) is left out, since it only numbers the rows.
- **Dates as values:** a column of dates, such as an xmACIS "last date" per year (`16-Oct`, `Oct 16`, `10/16` or `2025-10-16`), is read as dates. The chart then shows them as "Oct 16", ranks them as latest or earliest, and labels any trend line in days per decade.
- **Autoplot import:** in "Import from an IEM autoplot", paste the address of a plot made at [mesonet.agron.iastate.edu/plotting/auto](https://mesonet.agron.iastate.edu/plotting/auto/). Then choose which of its columns go into the chart. Not every autoplot offers its data for download.

## Running locally

Requires Python 3.11+.

```bash
pip install -r requirements.txt
streamlit run app.py
```

Then open http://localhost:8501.

To run the tests:

```bash
pip install -r requirements-dev.txt
pytest
```

The tests use saved IEM data for Ames, Iowa (`tests/fixtures`) and check the app's calculations against IEM's own published numbers. They don't need a network connection.

## Running in GitHub Codespaces

Opening the repo in a Codespace installs the requirements and starts the app automatically (see `.devcontainer/devcontainer.json`).

That configuration starts Streamlit with CORS and XSRF protection turned off, which file uploads need behind the Codespaces proxy. Don't reuse those flags for a public deployment.

## Fonts

The charts use Proxima Nova in the Weather Impact 2.0 style guide's weights, from the `fonts` folder: Extrabold for data labels and call-outs, and Semibold with bold formatting added for the X and Y axes (as Max does it). The app falls back to the default sans-serif font when those files aren't there. Proxima Nova is a commercial font, so make sure you're licensed to use and distribute it.
