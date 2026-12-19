# download-gta6

[![Python](https://img.shields.io/badge/python-3.15%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows-0078D6?logo=windows&logoColor=white)](#requirements)
[![Package Manager](https://img.shields.io/badge/uv-inline%20script-DE5FE9?logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![HTTP](https://img.shields.io/badge/http-curl__cffi-2E3440)](https://github.com/lexiforest/curl_cffi)
[![TUI](https://img.shields.io/badge/TUI-Rich-4B8BBE)](https://github.com/Textualize/rich)

A Windows command-line downloader for multi-part FuckingFast links. It reads a list of URLs from `links.txt`, resolves the direct download URLs, downloads parts in parallel with resume support, and optionally extracts the archive when the download completes.

## Features

- **Batch download from `links.txt`** — processes a numbered list of part URLs in order.
- **Parallel downloads** — downloads multiple parts concurrently (default: 4 workers).
- **Resume support** — incomplete downloads are stored as `.part` files and resumed with HTTP range requests on the next run.
- **Automatic URL resolution** — resolves FuckingFast page links to direct download URLs by handling the site flow (`/f/<id>/go` -> `hx-redirect`).
- **Cloudflare-aware requests** — uses `curl_cffi` browser impersonation for the initial page/request flow.
- **Progress UI** — per-part and overall progress bars with transfer speed and ETA (Rich).
- **Interactive controls** — pause, resume, or quit during download.
- **Retry and stall handling** — retries failed parts with backoff and aborts stalled transfers.
- **Disk space check** — estimates required free space before downloading/extracting.
- **Optional extraction** — extracts the finished archive with WinRAR (`UnRAR.exe`), 7-Zip (`7z.exe`), or NanaZip (`NanaZipC`).
- **Persistent settings** — saves the last selected download/extract paths and extractor choice to `settings.json`.

## Requirements

- **OS:** Windows (uses `msvcrt` for keyboard input and Windows-style default paths)
- **Python:** 3.15+ (as declared in the script metadata)
- **Python packages:**
  - `curl-cffi>=0.17.1`
  - `questionary>=2.1.1`
  - `rich>=15.0.0`
- **Optional (for extraction):** WinRAR, 7-Zip, or NanaZip

## Installation

### Option 1: Run with uv (recommended)

[uv](https://docs.astral.sh/uv/) can read the inline script metadata and install dependencies automatically.

```powershell
uv run download.py
```

### Option 2: Run with Python/pip

```powershell
pip install "curl-cffi>=0.17.1" "questionary>=2.1.1" "rich>=15.0.0"
python download.py
```

## Usage

1. Place `links.txt` in the same directory as the script.
2. Run the script.
3. Choose the download directory.
4. Choose where to extract the archive (or skip extraction by not selecting an extractor).
5. Wait for downloads to finish. If an extractor is configured, extraction starts automatically after a successful download.

```powershell
uv run download.py
```

### Runtime controls

| Key | Action |
|-----|--------|
| `P` | Pause downloads |
| `R` | Resume downloads |
| `Q` | Quit (partial `.part` files are kept for resume) |

## `links.txt` format

`links.txt` must be located next to the script. It should contain one FuckingFast URL per line.

```text
https://fuckingfast.co/<id>#File_Name.part01.rar
https://fuckingfast.co/<id>#File_Name.part02.rar
https://fuckingfast.co/<id>#File_Name.part03.rar
```

Notes:
- The file name is taken from the URL fragment after `#`.
- The target folder name is derived from the first link's file name (the part before `_--_`).
- Empty lines are ignored.

## Output layout

The script creates a game-named folder inside the selected download directory:

```text
<download-base>/
  <game-name>/
    File_Name.part01.rar
    File_Name.part01.rar.part   (temporary, while downloading)
    download.log
    extracted/                  (default extraction location, if selected)
```

If you choose a separate extraction base, the extracted files are placed in:

```text
<extract-base>/<game-name>/
```

## Configuration

Settings are stored in `settings.json` next to the script:

```json
{
  "download": "D:\\Games",
  "extract": "C:\\Games",
  "extractor": "7-Zip"
}
```

- `download`: base download directory
- `extract`: base extraction directory (`null` means extract into `<download>/<game-name>/extracted`)
- `extractor`: `WinRAR`, `7-Zip`, or `NanaZip`

Invalid settings are ignored and the script falls back to interactive prompts.

## How it works

For each link, the script:

1. Extracts the file ID from the FuckingFast URL.
2. Fetches the file page with a browser-impersonated `curl_cffi` session.
3. Sends a POST request to `https://fuckingfast.co/f/<id>/go` with the required headers.
4. Reads the direct URL from the `hx-redirect` response header.
5. Streams the file to disk, writing progress to a temporary `.part` file.
6. Renames the `.part` file to the final `.rar` file after a complete download.

If a download is interrupted, the next run detects existing `.part`/completed files and continues where possible.

## Notes

- This project is Windows-only in its current form.
- The script is designed for multi-part RAR archives named in the FitGirl-style convention used by the first link.
- Extraction uses non-overwrite flags (`-o-` for UnRAR, `-aos` for 7-Zip/NanaZip), so existing extracted files are skipped.
- Direct links may expire; retries request a fresh direct URL.

## Disclaimer

This tool is provided for downloading and extracting archives from URLs you supply. You are responsible for ensuring that you have the right to download, possess, and use the content referenced by your `links.txt`, and for complying with applicable laws and platform terms.

## Topics

`windows` `python` `downloader` `cli` `rich` `curl-cffi` `rar` `archive-extractor` `7zip` `winrar` `resume-download`
