# /// script
# requires-python = ">=3.15"
# dependencies = [
#     "curl-cffi>=0.17.1",
#     "questionary>=2.1.1",
#     "rich>=15.0.0",
# ]
# ///
import os, re, sys, time, json, shutil, subprocess, msvcrt, threading
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from curl_cffi import requests
import questionary
from rich.console import Console
from rich.theme import Theme
from rich.progress import (
    Progress,
    TextColumn,
    BarColumn,
    DownloadColumn,
    TransferSpeedColumn,
    TimeRemainingColumn,
)

LINKS_FILE = Path(__file__).with_name("links.txt")
SETTINGS = Path(__file__).with_name("settings.json")
if not LINKS_FILE.exists():
    sys.exit(f"links.txt not found. Put it in the same folder as this script: {LINKS_FILE}")
LINKS = [
    l.strip() for l in LINKS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()
]
# folder named after the game: "Game_Name_--_fitgirl-repacks.site_--_.part01.rar" -> "Game_Name"
GAME = LINKS[0].split("#", 1)[-1].split("_--_")[0]
DEST = LOG = None  # set in main() from the user's choice
# name -> (kind, candidate exe paths); 7-Zip and NanaZip share the 7z command line
EXTRACTORS = {
    "WinRAR": ("unrar", [r"C:\Program Files\WinRAR\UnRAR.exe", r"C:\Program Files (x86)\WinRAR\UnRAR.exe", shutil.which("unrar")]),
    "7-Zip": ("7z", [r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"]),
    "NanaZip": ("7z", [shutil.which("NanaZipC")]),
}
STALL_TIMEOUT = 30
RETRIES = 5
WORKERS = 4

running = threading.Event()  # cleared while paused
running.set()


class Paused(Exception):
    pass

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class PartOrderedProgress(Progress):
    # parts start in resolve order, show them by part number (Total has no "part" field -> stays on top)
    def get_renderables(self):
        yield self.make_tasks_table(
            sorted(self.tasks, key=lambda t: t.fields.get("part", 0))
        )


# pastel palette; progress.* / bar.* are rich's own style names for the progress columns
THEME = Theme({
    "ok": "#b5e5b0", "err": "#f4a6a6", "warn": "#f9e2af", "info": "#a6d5f0", "muted": "#9a9ab0",
    "accent": "bold #cdb4f5",
    "bar.complete": "#cdb4f5", "bar.finished": "#b5e5b0", "bar.pulse": "#f5c2e7", "bar.back": "#3a3a4a",
    "progress.percentage": "#f5c2e7", "progress.download": "#a6d5f0",
    "progress.data.speed": "#b5e5b0", "progress.remaining": "#f9e2af", "progress.elapsed": "#9a9ab0",
})
QSTYLE = questionary.Style([
    ("qmark", "fg:#cdb4f5 bold"), ("question", "bold"), ("answer", "fg:#a6d5f0 bold"),
    ("pointer", "fg:#f5c2e7 bold"), ("highlighted", "fg:#f5c2e7 bold"),
    ("selected", "fg:#b5e5b0"), ("disabled", "fg:#6c6c80 italic"), ("validation-toolbar", "bg:#f4a6a6 fg:#1e1e2e"),
])

progress = PartOrderedProgress(
    TextColumn("{task.description}"),
    BarColumn(),
    TextColumn("{task.percentage:>5.1f}%", style="progress.percentage"),
    DownloadColumn(),
    TransferSpeedColumn(),
    TimeRemainingColumn(elapsed_when_finished=True),
    speed_estimate_period=60,
    console=Console(theme=THEME),
)


def log(msg, style=None, show=True):
    line = time.strftime("%H:%M:%S") + " " + msg
    if show:
        progress.console.print(line, style=style, highlight=False)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def extract_id(url):
    # https://fuckingfast.co/pz8s3hqei9jc#...
    m = re.search(r"fuckingfast\.co/([A-Za-z0-9]+)", url)
    if not m:
        raise ValueError(f"can't parse id: {url}")
    return m.group(1)


def extract_name(url):
    # after #
    if "#" in url:
        return url.split("#", 1)[1]
    return extract_id(url) + ".rar"


def get_direct_url(s, file_id):
    page_url = f"https://fuckingfast.co/{file_id}"
    r = s.get(page_url, timeout=30, headers={"User-Agent": UA})
    r.raise_for_status()
    if "Just a moment" in r.text[:500]:
        raise RuntimeError("Cloudflare challenge page returned (not solved)")
    go = s.post(
        f"https://fuckingfast.co/f/{file_id}/go",
        timeout=30,
        headers={
            "User-Agent": UA,
            "Content-Type": "application/x-www-form-urlencoded",
            "HX-Request": "true",
            "HX-Current-URL": page_url,
            "Origin": "https://fuckingfast.co",
            "Referer": page_url,
        },
        data="",
    )
    go.raise_for_status()
    redir = go.headers.get("hx-redirect") or go.headers.get("HX-Redirect")
    if not redir:
        # sometimes body contains url
        body = go.text.strip()
        if body.startswith("http"):
            redir = body
        else:
            raise RuntimeError(
                f"no hx-redirect; status={go.status_code} body={body[:200]!r}"
            )
    return redir


def clean_dir(s):
    p = Path(s.strip().strip('"'))
    return p if p.is_absolute() and Path(p.anchor).exists() else None


def ask_dir(question, default):
    answer = questionary.path(
        question,
        default=default,
        only_directories=True,
        validate=lambda s: clean_dir(s) is not None or r"Enter a full path on an existing drive, e.g. D:\Games",
        style=QSTYLE,
    ).unsafe_ask()
    return clean_dir(answer)


def load_settings():
    """Read settings.json; drop anything invalid (with a warning) so the prompts fall back to defaults."""
    if not SETTINGS.exists():
        return {}
    warn = lambda msg: progress.console.print(f"[warn]settings.json: {msg}, using defaults for it[/]")
    try:
        cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        warn(f"not valid JSON ({e})")
        return {}
    if not isinstance(cfg, dict):
        warn("expected a JSON object")
        return {}
    valid = {}
    for key in ("download", "extract"):
        v = cfg.get(key)
        if v is None:
            continue
        if isinstance(v, str) and clean_dir(v):
            valid[key] = v
        else:
            warn(f"'{key}' is not a full path on an existing drive: {v!r}")
    ext = cfg.get("extractor")
    if ext is not None:
        if ext in EXTRACTORS:
            valid["extractor"] = ext
        else:
            warn(f"unknown extractor {ext!r} (expected one of {', '.join(EXTRACTORS)})")
    return valid


def find_extractors():
    found = {}
    for name, (kind, paths) in EXTRACTORS.items():
        exe = next((p for p in paths if p and Path(p).exists()), None)
        if exe:
            found[name] = (kind, exe)
    return found


def extract_cmd(kind, exe, archive, out):
    # both skip files that already exist, so a rerun doesn't re-extract everything
    if kind == "unrar":
        return [exe, "x", "-o-", str(archive), str(out) + os.sep]
    return [exe, "x", "-aos", f"-o{out}", str(archive)]


def ask_paths():
    """Ask where to download and extract; remembers the answers in settings.json."""
    c = progress.console
    c.print(f"[accent]{GAME}[/]  [muted]({len(LINKS)} parts)[/]")
    c.print(f"[muted]links.txt must be in the same folder as this script: {LINKS_FILE.parent}[/]\n")
    cfg = load_settings()
    c.print(f"[muted]A folder named '{GAME}' will be created inside the folder you enter.[/]")
    base = ask_dir("Download folder", cfg.get("download", r"D:\Games"))
    dest = base / GAME
    c.print(f"  → parts: [info]{dest}[/]\n")
    extract_base = None
    here = f"Into the download folder ({dest / 'extracted'})"
    elsewhere = "Somewhere else (e.g. another drive)"
    where = questionary.select(
        "Where should the game be extracted?",
        choices=[here, elsewhere],
        default=elsewhere if cfg.get("extract") else here,
        style=QSTYLE,
    ).unsafe_ask()
    if where == elsewhere:
        c.print(f"[muted]A folder named '{GAME}' will be created inside the folder you enter.[/]")
        extract_base = ask_dir("Extract to folder", cfg.get("extract") or r"C:\Games")
    out = extract_base / GAME if extract_base else dest / "extracted"
    c.print(f"  → game:  [info]{out}[/]\n")
    tools = find_extractors()
    tool = None
    if not tools:
        c.print("[warn]No RAR tool found (WinRAR, 7-Zip, NanaZip). Parts will be downloaded but not extracted.[/]\n")
    else:
        tool = questionary.select(
            "Extractor",
            choices=[questionary.Choice(n, disabled=None if n in tools else "not installed") for n in EXTRACTORS],
            default=cfg.get("extractor") if cfg.get("extractor") in tools else next(iter(tools)),
            style=QSTYLE,
        ).unsafe_ask()
        c.print()
    SETTINGS.write_text(
        json.dumps({"download": str(base), "extract": extract_base and str(extract_base), "extractor": tool}),
        encoding="utf-8",
    )
    return dest, out, tool and tools[tool]


def check_free_space(archive_total, downloaded, out):
    # shortcut: extracted size is assumed ~= archive size, real installs need more; fine as a first warning
    need = {}
    for path, size in ((DEST, archive_total - downloaded), (out, archive_total)):
        need[path.anchor.upper()] = need.get(path.anchor.upper(), 0) + size
    for drive, size in need.items():
        free = shutil.disk_usage(drive).free
        if free < size:
            log(
                f"✗ Not enough disk space: need ~{size/1e9:.1f} GB, free {free/1e9:.1f} GB on {drive}",
                style="err",
            )
            sys.exit(3)


def download_file(s, url, dest_path, label, overall, part):
    tmp = dest_path.with_suffix(dest_path.suffix + ".part")
    existing = tmp.stat().st_size if tmp.exists() else 0
    partial = existing
    headers = {"User-Agent": UA}
    # try resume if partial exists
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
    # for streams curl_cffi treats timeout as "abort if no data for N seconds" (stall detection)
    with s.stream("GET", url, timeout=STALL_TIMEOUT, headers=headers) as r:
        if r.status_code == 416:
            # range not satisfiable - maybe already complete
            tmp.rename(dest_path)
            return dest_path.stat().st_size
        r.raise_for_status()
        mode = "ab" if existing > 0 and r.status_code == 206 else "wb"
        if mode == "wb":
            existing = 0
            progress.advance(
                overall, -partial
            )  # server ignored Range, partial bytes are discarded
        total = None
        cr = r.headers.get("content-range")
        if cr:
            # bytes start-end/total
            m = re.search(r"/(\d+)", cr)
            if m:
                total = int(m.group(1))
        elif r.headers.get("content-length"):
            total = existing + int(r.headers["content-length"])
        task = progress.add_task(label, total=total, completed=existing, part=part)
        try:
            with tmp.open(mode) as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if not running.is_set():
                        # drop the connection instead of idling (stall timeout would kill it); .part resumes later
                        raise Paused()
                    if chunk:
                        f.write(chunk)
                        progress.advance(task, len(chunk))
                        progress.advance(overall, len(chunk))
        finally:
            progress.remove_task(task)
    tmp.rename(dest_path)
    return dest_path.stat().st_size


def probe_size(url):
    s = requests.Session(impersonate="chrome")
    with s.stream(
        "GET",
        get_direct_url(s, extract_id(url)),
        timeout=STALL_TIMEOUT,
        headers={"User-Agent": UA, "Range": "bytes=0-0"},
    ) as r:
        return int(r.headers["content-range"].rsplit("/", 1)[1])


def fetch_part(i, url, overall):
    """Download one part with retries; returns an error string or None."""
    name = extract_name(url)
    label = f"[{i}/{len(LINKS)}] {name.rsplit('_--_', 1)[-1].lstrip('_.')}"
    file_id = extract_id(url)
    attempt = 0
    while attempt < RETRIES:
        running.wait()
        attempt += 1
        log(f"[{i}/{len(LINKS)}] Resolving: {name} (attempt {attempt})", show=False)
        try:
            # fresh session + link each attempt: direct links can expire
            s = requests.Session(impersonate="chrome")
            direct = get_direct_url(s, file_id)
            log(f"  direct: {direct[:90]}...", show=False)
            size = download_file(s, direct, DEST / name, label, overall, i)
            log(f"✓ {label} ({size/1024/1024:.1f} MB)", style="ok")
            return None
        except Paused:
            attempt -= 1  # pausing is not a failure
        except Exception as e:
            if attempt == RETRIES:
                log(f"✗ {label}: {e}", style="err")
                return str(e)
            delay = 15 * attempt
            log(
                f"↻ {label}: {e} — retry {attempt}/{RETRIES - 1} in {delay}s",
                style="warn",
            )
            time.sleep(delay)


def main():
    global DEST, LOG
    DEST, out, extractor = ask_paths()
    LOG = DEST / "download.log"
    DEST.mkdir(parents=True, exist_ok=True)
    links = LINKS
    log(f"Starting: {len(links)} links -> {DEST}")

    names = [extract_name(u) for u in links]
    done_bytes = sum(
        p.stat().st_size
        for n in names
        for p in (DEST / n, DEST / (n + ".part"))
        if p.exists()
    )
    pending = []
    for i, (url, name) in enumerate(zip(links, names), 1):
        dest = DEST / name
        if dest.exists() and dest.stat().st_size > 0:
            log(
                f"✓ [{i}/{len(links)}] {name.rsplit('_--_', 1)[-1].lstrip('_.')} (exists)",
                style="ok",
            )
        else:
            pending.append((i, url))

    archive_total = None
    if pending:
        try:
            # shortcut: assumes every part is as big as the probed one (last part is smaller), ETA is slightly pessimistic
            archive_total = probe_size(pending[0][1]) * len(links)
        except Exception as e:
            log(f"size probe failed ({e}), skipping disk space check", style="warn")
    if archive_total:
        check_free_space(archive_total, done_bytes, out)

    failed = []
    with progress:
        overall = progress.add_task(
            "[accent]Total", total=archive_total, completed=done_bytes
        )
        pool = ThreadPoolExecutor(WORKERS)
        futures = {
            pool.submit(fetch_part, i, url, overall): names[i - 1] for i, url in pending
        }
        log("Keys: [P] pause  [R] resume  [Q] quit", style="info")
        try:
            # short waits keep keys and Ctrl+C responsive (a blocking wait would hang until downloads end)
            while wait(futures, timeout=0.2).not_done:
                while msvcrt.kbhit():
                    key = msvcrt.getwch().lower()
                    if key == "p" and running.is_set():
                        running.clear()
                        progress.update(overall, description="[warn]Total (paused)")
                        log("⏸ Paused, press R to resume", style="warn")
                    elif key == "r" and not running.is_set():
                        running.set()
                        progress.update(overall, description="[accent]Total")
                        log("▶ Resumed", style="ok")
                    elif key == "q":
                        raise KeyboardInterrupt
        except KeyboardInterrupt:
            progress.stop()
            log(
                "Stopped; partial files are kept and will resume on next run",
                style="warn",
            )
            os._exit(130)
        pool.shutdown()
        failed = [(n, f.result()) for f, n in futures.items() if f.result()]

    ok = len(links) - len(failed)
    log(f"Finished. ok={ok}/{len(links)} failed={len(failed)}")
    if failed:
        log("Failed files:")
        for n, err in failed:
            log(f"  - {n}: {err}")
        sys.exit(2)

    if not extractor:
        log(f"No extractor; extract {DEST / names[0]} manually", style="warn")
        return
    kind, exe = extractor
    # the tool finds the remaining volumes by itself from part01
    log(f"Extracting {names[0]} -> {out} ({Path(exe).name})")
    rc = subprocess.run(extract_cmd(kind, exe, DEST / names[0], out)).returncode
    if kind == "unrar" and rc == 10:  # unrar: nothing to extract, everything already there
        rc = 0
    log(
        "✓ Extracted" if rc == 0 else f"✗ {Path(exe).name} exit code {rc}",
        style="ok" if rc == 0 else "err",
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
