"""Discover + download FIA F2 event timing PDFs.

The FIA publishes post-session timing packs per event at
  https://www.fia.com/events/formula-2-championship/season-{year}/{slug}/eventtiming-information
with files like
  /sites/default/files/2025_24_uae_f2_r2_timing_featureracehistorychart_v01.pdf
({nn} = the host F1 weekend's round number; r1=Sprint, r2=Feature, q0=Quali, p0=Practice).

Publication is patchy (e.g. Melbourne 2025 pack never appeared), so discovery is
page-scrape based with graceful absence handling, not URL construction.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests

BASE = "https://www.fia.com"
CHAMPIONSHIP = {"f2": "formula-2-championship", "f3": "fia-formula-3-championship"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) f2strat/0.1"}

# Verified live 2026-07-02 (HTTP 200 on eventtiming-information).
# melbourne (Rd 1) has no 2025 event page / PDF pack — confirmed missing.
EVENTS = {
    2025: [
        "sakhir", "jeddah", "imola", "monte-carlo", "barcelona", "spielberg",
        "silverstone", "spa-francorchamps", "budapest", "monza", "baku",
        "lusail", "yas-marina",
    ],
    2026: [  # season in progress; extend as events happen (probe: see README)
        "melbourne", "miami", "monaco", "montreal", "spielberg", "silverstone",
    ],
}

def pdf_re(series: str):
    return re.compile(r'href="(/sites/default/files/[^"]*_' + series + r'_[^"]*timing[^"]*\.pdf)"')


def event_page(year: int, slug: str, series: str = "f2") -> str:
    return (f"{BASE}/events/{CHAMPIONSHIP[series]}/season-{year}/{slug}"
            "/eventtiming-information")


def discover_event(year: int, slug: str, session: requests.Session,
                   series: str = "f2") -> list[str]:
    """Return the timing PDF paths listed on an event page ([] if missing)."""
    r = session.get(event_page(year, slug, series), headers=UA, timeout=30)
    if r.status_code == 404:
        return []
    r.raise_for_status()
    return sorted(set(pdf_re(series).findall(r.text)))


F3_EVENTS = {  # probed 2026-07-02
    2025: ["sakhir", "imola", "monte-carlo", "barcelona", "spielberg",
           "silverstone", "spa-francorchamps", "budapest", "monza"],
    2026: ["melbourne", "monaco", "spielberg", "silverstone"],
}


def download(year: int, out_root: Path, slugs: list[str] | None = None,
             delay: float = 0.4, series: str = "f2") -> dict:
    """Download every listed timing PDF for the season. Returns a manifest."""
    session = requests.Session()
    manifest = {"year": year, "fetched_at": time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime()),
                "events": {}}
    default = (EVENTS if series == "f2" else F3_EVENTS).get(year, [])
    for slug in slugs or default:
        paths = discover_event(year, slug, session, series)
        ev_dir = out_root / str(year) / slug
        files = []
        for p in paths:
            name = p.rsplit("/", 1)[-1]
            dest = ev_dir / name
            if not dest.exists():
                ev_dir.mkdir(parents=True, exist_ok=True)
                r = session.get(BASE + p, headers=UA, timeout=60)
                if r.status_code != 200 or not r.content.startswith(b"%PDF"):
                    print(f"  !! {name}: HTTP {r.status_code} / not a PDF — skipped")
                    continue
                dest.write_bytes(r.content)
                time.sleep(delay)
            files.append(name)
        manifest["events"][slug] = files
        status = f"{len(files)} PDFs" if files else "NO PACK PUBLISHED"
        print(f"[fia] {year} {slug}: {status}")
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / f"manifest_{year}.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat fetch-pdfs")
    p.add_argument("--year", type=int, default=2025)
    p.add_argument("--out", type=Path, default=Path("data/pdfs"))
    p.add_argument("--events", nargs="*", help="subset of event slugs")
    p.add_argument("--series", default="f2", choices=["f2", "f3"])
    args = p.parse_args(argv)
    download(args.year, args.out, args.events, series=args.series)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
