"""Recreate race-day visuals AFTER THE FACT, from permanent data — the
guaranteed fallback if tomorrow's live snapshot recorder (tools/snapshot_live.py)
didn't run, or ran short, or the FIA docs/replay page weren't ready yet.

Two independent sources, either is enough on its own:
  1. logs/live_pages/lap_*.html — archived by f2strat.live_advisor every time
     it updated during the race (advisor calls, gap-ish state at that lap).
  2. data/recordings/F2_*.jsonl — the raw SignalR feed; every lap/pit/position
     ever transmitted lives here regardless of any other tool's uptime. Once
     the FIA publishes the race and `python -m f2strat build-db` + `viewer`
     run, site/2026-silverstone.html (the real replay+pit-wall page) exists
     and can be screenshot lap-by-lap the same way Spielberg's was tested.

Usage:
  python tools/recreate_race_visuals.py --from live_pages   # from the archive
  python tools/recreate_race_visuals.py --from replay       # from the real
                                                             # replay page
                                                             # (needs site/2026-silverstone.html)
Both render PNGs to logs/recreated_shots/ and assemble a raw MP4 next to it —
same mechanical, no-AI method as snapshot_live.py's --assemble.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
OUT = ROOT / "logs" / "recreated_shots"


def shot(url: str, dest: Path) -> bool:
    r = subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--window-size=1280,900",
         f"--screenshot={dest}", url], capture_output=True, timeout=30)
    return dest.exists() and dest.stat().st_size > 1000


def from_live_pages() -> int:
    pages = sorted((ROOT / "logs" / "live_pages").glob("lap_*.html"))
    if not pages:
        print("no archived live pages found — try --from replay instead")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in pages:
        dest = OUT / f"{p.stem}.png"
        if shot(p.resolve().as_uri(), dest):
            n += 1
    print(f"rendered {n}/{len(pages)} archived pit-wall pages -> {OUT}")
    return 0


def from_replay(n_laps: int = 29) -> int:
    page = ROOT / "site" / "2026-silverstone.html"
    if not page.exists():
        print(f"{page} does not exist yet — run the pipeline once the FIA "
              f"has published the race (python -m f2strat build-db/viewer), "
              f"or fetch it via build_site.py first")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = ROOT / "logs" / "_replay_frame.html"
    base_html = page.read_text(encoding="utf-8")
    n = 0
    for i in range(2 * n_laps + 1):
        lap = round(1 + i * 0.5, 1)
        injected = base_html.replace(
            "</body>", f"<script>pos={lap};render(true);</script></body>")
        tmp.write_text(injected, encoding="utf-8")
        dest = OUT / f"lap_{lap:05.1f}.png"
        if shot(tmp.resolve().as_uri(), dest):
            n += 1
    print(f"rendered {n} replay frames -> {OUT}")
    return 0


def assemble() -> None:
    shots = sorted(OUT.glob("*.png"))
    if not shots:
        print("nothing to assemble")
        return
    listfile = OUT / "_list.txt"
    listfile.write_text("\n".join(f"file '{p.name}'\nduration 0.5" for p in shots),
                        encoding="utf-8")
    out = ROOT / "site" / "silverstone-recreated.mp4"
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", str(listfile), "-vf", "scale=1280:-2,fps=4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
         str(out)], cwd=OUT, capture_output=True)
    print(f"{len(shots)} frames -> {out} (ffmpeg rc={r.returncode})")


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="src", choices=["live_pages", "replay"],
                   default="live_pages")
    p.add_argument("--no-assemble", action="store_true")
    args = p.parse_args(argv)
    rc = from_live_pages() if args.src == "live_pages" else from_replay()
    if rc == 0 and not args.no_assemble:
        assemble()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
