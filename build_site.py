"""Build the static site (site/): index + a replay page per feature race."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from f2strat.models.scrisk import sc_stats
from f2strat.rivals import profile_season, render_rivals_html
from f2strat.viewer import build_payload, render_html

TEAM = "campos"
SITE = Path("site")
NOINDEX = '<meta name="robots" content="noindex">'
DISCLAIMER = (
    '<div style="max-width:1280px;margin:18px auto 0;color:#898781;font-size:11.5px">'
    "Unofficial personal project — not affiliated with the FIA, Formula 2 or any team. "
    "Timing data © FIA / Formula Motorsport Limited, reproduced for personal, "
    "non-commercial analysis only.</div>")

SEASONS = [  # (db, prior_db, year)
    (Path("data/f2.sqlite"), None, 2025),
    (Path("data/f2_2026.sqlite"), Path("data/f2.sqlite"), 2026),
]
# F3: Campos races there too — replays + rivals WITHOUT pit-strategy advice
# (no mandatory stop in F3), see viewer advise=False
F3_SEASONS = [
    (Path("data/f3_2025.sqlite"), None, 2025),
    (Path("data/f3_2026.sqlite"), Path("data/f3_2025.sqlite"), 2026),
]


def main() -> int:
    SITE.mkdir(exist_ok=True)
    cards = {2025: [], 2026: []}
    for db, prior, year in SEASONS:
        if not db.exists():
            continue
        con = sqlite3.connect(db)
        events = [(e, r) for e, r in con.execute(
            "SELECT event, round FROM sessions WHERE session_code='r2' AND year=? "
            "ORDER BY round", (year,))]
        con.close()
        season_profiles = profile_season(db)   # rival intel, once per season
        risk_all = sc_stats([db, prior] if prior else [db])
        for event, rnd in events:
            try:
                payload = build_payload(db, event, prior, team=TEAM,
                                        profiles=season_profiles,
                                        sc_risk_all=risk_all)
            except Exception as exc:  # noqa: BLE001
                print(f"  !! {year} {event}: {exc!r} — skipped")
                continue
            html = render_html(payload).replace("</title>", "</title>\n" + NOINDEX)
            html = html.replace("</body>", DISCLAIMER + "</body>")
            name = f"{year}-{event}.html"
            (SITE / name).write_text(html, encoding="utf-8")
            n_flags = sum(len(f["flags"]) for f in payload["frames"])
            cards[year].append((event, name, payload["nLaps"], n_flags))
            print(f"[site] {name} ({payload['nLaps']} laps, {n_flags} pit-wall calls)")

    # F3 replays (no pit advice) + season profiles
    f3_cards = {2025: [], 2026: []}
    for db, prior, year in F3_SEASONS:
        if not db.exists():
            continue
        con = sqlite3.connect(db)
        events = [e for (e,) in con.execute(
            "SELECT event FROM sessions WHERE session_code='r2' AND year=? "
            "ORDER BY round", (year,))]
        con.close()
        for event in events:
            try:
                payload = build_payload(db, event, prior, team=TEAM, advise=False)
            except Exception as exc:  # noqa: BLE001
                print(f"  !! f3 {year} {event}: {exc!r} — skipped")
                continue
            html = render_html(payload).replace("</title>", "</title>\n" + NOINDEX)
            html = html.replace("</body>", DISCLAIMER + "</body>")
            name = f"f3-{year}-{event}.html"
            (SITE / name).write_text(html, encoding="utf-8")
            f3_cards[year].append((event, name, payload["nLaps"], 0))
            print(f"[site] {name} ({payload['nLaps']} laps)")

    # competitor-analysis dashboards
    rival_cards = []
    for db, _, year in SEASONS + [(d, p, y) for d, p, y in F3_SEASONS]:
        if not db.exists():
            continue
        is_f3 = "f3" in str(db)
        profiles = profile_season(db)
        if not profiles:
            continue
        name = f"rivals-f3-{year}.html" if is_f3 else f"rivals-{year}.html"
        html = render_rivals_html(profiles, year,
                                  "F3" if is_f3 else "F2").replace(
            "</title>", "</title>\n" + NOINDEX).replace(
            "</body>", DISCLAIMER + "</body>")
        (SITE / name).write_text(html, encoding="utf-8")
        label = f"{year} F3 grid analysis" if is_f3 else f"{year} grid analysis"
        rival_cards.append(
            f'<a class="card" href="{name}"><div class="ev">{label}</div>'
            f'<div class="meta">{len(profiles)} drivers · pace / deg / sectors / '
            f'speed traps</div></a>')
        print(f"[site] {name} ({len(profiles)} drivers)")

    def card(ev, name, laps, flags):
        title = ev.replace("-", " ").title()
        return (f'<a class="card" href="{name}">'
                f'<div class="ev">{title}</div>'
                f'<div class="meta">Feature race · {laps} laps · '
                f'{flags} pit-wall calls</div></a>')

    sections = ""
    if rival_cards:
        sections += ("<h2>Competitor analysis</h2><div class='grid'>"
                     + "".join(reversed(rival_cards)) + "</div>")
    for year in (2026, 2025):
        if cards[year]:
            sections += f"<h2>{year} race replays</h2><div class='grid'>" + "".join(
                card(*c) for c in cards[year]) + "</div>"
    for year in (2026, 2025):
        if f3_cards[year]:
            sections += (f"<h2>{year} F3 race replays</h2><div class='grid'>"
                         + "".join(f'<a class="card" href="{n}"><div class="ev">'
                                   f'{e.replace("-", " ").title()}</div>'
                                   f'<div class="meta">F3 feature · {l} laps</div></a>'
                                   for e, n, l, _ in f3_cards[year]) + "</div>")

    (SITE / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">{NOINDEX}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>F2 race-strategy replays — Campos pit wall</title>
<style>
body{{background:#0d0d0d;color:#fff;font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
  padding:28px;max-width:1000px;margin:0 auto}}
h1{{font-size:22px}} h2{{font-size:15px;color:#898781;margin:26px 0 10px;text-transform:uppercase;letter-spacing:.08em}}
p{{color:#c3c2b7;max-width:640px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}}
.card{{background:#1a1a19;border:1px solid rgba(255,255,255,.1);border-radius:10px;
  padding:14px;text-decoration:none;color:#fff;display:block}}
.card:hover{{border-color:#3987e5}}
.ev{{font-weight:600;margin-bottom:4px}} .meta{{color:#898781;font-size:12px}}
</style></head><body>
<h1>F2 race-strategy replays</h1>
<p>Lap-by-lap replays of FIA Formula 2 feature races with a live strategy engine
running as if on the pit wall: gap board, safety-car detection, pit-window advice
and flagged opportunities (undercut threats, SC cheap stops, rejoin traffic) for
<b>Campos Racing</b>. The engine only ever sees data up to the current lap.</p>
{sections}
{DISCLAIMER}
</body></html>""", encoding="utf-8")
    print(f"[site] index.html ({sum(len(v) for v in cards.values())} races)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
