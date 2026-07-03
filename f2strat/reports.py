"""Per-session competitive-analysis memos (house format: BLUF -> findings ->
table -> Campos focus -> caveats), for F2 and F3, generated automatically by
the weekend pipeline after each session's documents land.

Session types:
  p0  free practice  — long-run read (delegates to f2strat.fp)
  q0  qualifying     — grid, gaps to pole, Campos focus (doc-driven: works
                       the moment the classification PDF exists, before any race)
  r1  sprint race    — result, clean race-pace deltas, SC phases, Campos focus
  r2  feature race   — r1 content + pit-stop timeline + strategy verdict vs the
                       free-track window (F2 only; F3 has no mandatory stop)

CLI: python -m f2strat report --event silverstone --session q0 [--series f3]
Writes reports/<series>-<year>-<event>-<sess>.md and, with --html, a site page.
"""

from __future__ import annotations

import datetime as dt
import glob
import sqlite3
import statistics
from pathlib import Path

from f2strat.models.fit import fit_race, load_session, slow_laps
from f2strat.rivals import TEAM_PATTERN

SESSION_LABEL = {"p0": "Free Practice", "q0": "Qualifying",
                 "r1": "Sprint Race", "r2": "Feature Race"}


def _laptime(s: float | None) -> str:
    if s is None:
        return ""
    m = int(s // 60)
    return f"{m}:{s - 60 * m:06.3f}" if m else f"{s:.3f}"


def _campos(team: str | None) -> bool:
    return bool(team) and TEAM_PATTERN.lower() in team.lower()


def _hdr(series, event, year, sess, bluf: list[str]) -> list[str]:
    return [f"# {series.upper()} {event} {year} — {SESSION_LABEL[sess]}: "
            f"competitive analysis",
            f"_generated {dt.datetime.now():%Y-%m-%d %H:%M} · automated · "
            f"data: FIA timing documents_", "",
            "## BLUF", *[f"- {b}" for b in bluf], ""]


def quali_report(pdf_dir: Path, series, event, year) -> str | None:
    from f2strat.fia.parse import parse_quali_classification
    pdfs = sorted(glob.glob(str(pdf_dir / "*q0*classification*.pdf")))
    if not pdfs:  # timing pack not published yet: use the decision-doc download
        pdfs = sorted(glob.glob(f"logs/dd_*{event}*quali*classification*.pdf")) or                sorted(glob.glob("logs/dd_*quali*classification*.pdf"))
    if not pdfs:
        return None
    rows = parse_quali_classification(Path(pdfs[-1]))
    if len(rows) < 10:
        return None
    pole = rows[0]
    campos = [r for r in rows if _campos(r.get("team"))]
    bluf = [f"Pole: **{pole['driver']}** ({pole['team']}) "
            f"{_laptime(pole['best_s'])}" if pole.get("best_s") else
            f"Pole: **{pole['driver']}**"]
    for c in campos:
        gap = (f" (+{c['best_s'] - pole['best_s']:.3f})"
               if c.get("best_s") and pole.get("best_s") else "")
        bluf.append(f"Campos: **{c['driver']} P{c['pos']}**{gap}")
    tenth = rows[9]
    if tenth.get("best_s") and pole.get("best_s"):
        bluf.append(f"Top-10 covered by {tenth['best_s'] - pole['best_s']:.2f}s"
                    + (" — reverse-grid pole battle decided here (sprint)"
                       if series == "f2" else ""))
    md = _hdr(series, event, year, "q0", bluf)
    md += ["| pos | car | driver | team | best | gap |", "|---|---|---|---|---|---|"]
    for r in rows:
        gap = (f"+{r['best_s'] - pole['best_s']:.3f}"
               if r.get("best_s") and pole.get("best_s") and r["pos"] > 1 else "")
        star = " ★" if _campos(r.get("team")) else ""
        md.append(f"| {r['pos']} | {r['car']} | {r['driver']}{star} "
                  f"| {r['team']} | {_laptime(r.get('best_s'))} | {gap} |")
    md += ["", "## Caveats",
           "- Provisional classification; penalties may reshuffle the grid.",
           "- One-lap pace only — race-pace read comes from FP/race reports."]
    return "\n".join(md)


def race_report(db: Path, series, event, sess) -> str | None:
    con = sqlite3.connect(db)
    try:
        sid, laps, stops = load_session(con, event, sess)
    except KeyError:
        con.close()
        return None
    year = con.execute("SELECT year FROM sessions WHERE id=?", (sid,)).fetchone()[0]
    drivers = {c: (d, t) for c, d, t in con.execute(
        "SELECT car, driver, team FROM drivers WHERE session_id=?", (sid,))}
    con.close()
    n_laps = max(max(cl) for cl in laps.values())
    sc = slow_laps(laps)

    # result = final-lap order; pace = clean median delta vs field
    final = sorted(((cl[n_laps]["pos"], car) for car, cl in laps.items()
                    if n_laps in cl))
    clean_all, per_car = [], {}
    for car, cl in laps.items():
        outs = {s + 1 for s in stops.get(car, [])}
        v = [r["t"] for lap, r in cl.items() if not r["pit"] and lap != 1
             and lap not in sc and lap not in outs and r["t"]]
        per_car[car] = v
        clean_all += v
    field_med = statistics.median(clean_all) if len(clean_all) > 40 else None
    fit = fit_race(laps, stops, sc)

    winner = drivers.get(final[0][1], ("?", ""))[0] if final else "?"
    campos_line = []
    for pos, car in final:
        d, t = drivers.get(car, (f"#{car}", ""))
        if _campos(t):
            campos_line.append(f"{d} P{pos}")
    bluf = [f"Winner: **{winner}**",
            f"Campos: **{', '.join(campos_line) or 'no classified car'}**",
            f"SC/slow phases on laps {sorted(sc - {1})}" if sc - {1}
            else "No SC — clean green race",
            (f"Field deg (fitted): {fit['deg_median_s_per_lap']:+.3f} s/lap"
             if fit.get("ok") else "Deg fit: insufficient clean data")]
    md = _hdr(series, event, year, sess, bluf)
    md += ["| pos | driver | team | clean pace vs field | laps | stops |",
           "|---|---|---|---|---|---|"]
    for pos, car in final:
        d, t = drivers.get(car, (f"#{car}", ""))
        pace = (f"{statistics.median(per_car[car]) - field_med:+.3f}"
                if field_med and len(per_car[car]) >= 5 else "-")
        star = " ★" if _campos(t) else ""
        md.append(f"| {pos} | {d}{star} | {t} | {pace} "
                  f"| {max(laps[car])} | {len(stops.get(car, []))} |")

    if sess == "r2" and series == "f2":
        md += ["", "## Strategy verdict (one-stop feature)"]
        firsts = sorted((s[0], c) for c, s in stops.items() if s)
        if firsts:
            med_stop = statistics.median([f for f, _ in firsts])
            early = sum(1 for f, _ in firsts if f <= 9)
            md.append(f"- First stops: median lap {med_stop:.0f}; "
                      f"{early}/{len(firsts)} cars rushed the window (lap <=9).")
            sc_stops = sum(1 for f, _ in firsts if f in sc or f + 1 in sc)
            if sc_stops:
                md.append(f"- {sc_stops} stops taken under/adjacent to SC "
                          f"(cheap-stop regime).")
            for f, c in firsts:
                d, t = drivers.get(c, (f"#{c}", ""))
                if _campos(t):
                    md.append(f"- Campos: {d} stopped lap {f}"
                              + (" (under SC)" if f in sc or f + 1 in sc else ""))
    md += ["", "## Caveats",
           "- Clean-pace deltas exclude SC/in/out/first laps; small samples for "
           "cars with traffic-heavy races.",
           "- Deg fit is field-level; per-driver splits live on the rivals page.",
           "- Positions from the history chart's final lap (provisional)."]
    return "\n".join(md)


CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PDF_CSS = """@page { size: A4; margin: 16mm; }
body{font:10.5pt/1.5 'Segoe UI',-apple-system,sans-serif;color:#111;margin:0}
h1{font-size:16pt;border-bottom:2px solid #1c5cab;padding-bottom:4px;margin:0 0 6pt}
h2{font-size:12.5pt;color:#1c5cab;margin:14pt 0 4pt}
p{margin:4pt 0} em{color:#555}
table{border-collapse:collapse;width:100%;font-size:9pt;margin:6pt 0}
th,td{border:1px solid #bbb;padding:2.5pt 5pt;text-align:left}
th{background:#e8eef7} tr:nth-child(even) td{background:#f5f8fc}
li{margin:2pt 0}"""


def write_pdf(md: str, out_pdf: Path, title: str) -> bool:
    """House-style A4 PDF via headless Chrome (same route as the CV toolchain)."""
    import subprocess
    import tempfile

    import markdown as mdlib
    body = mdlib.markdown(md, extensions=["tables"])
    html = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}"
            f"</title><style>{PDF_CSS}</style></head><body>{body}</body></html>")
    tmp = Path(tempfile.gettempdir()) / (out_pdf.stem + "_print.html")
    tmp.write_text(html, encoding="utf-8")
    out_pdf.parent.mkdir(exist_ok=True)
    r = subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
         f"--print-to-pdf={out_pdf.resolve()}", tmp.as_uri()],
        capture_output=True, timeout=120)
    return out_pdf.exists()


def wrap_html(md: str, title: str, pdf_name: str | None = None) -> str:
    pdf_link = (f"<a href='{pdf_name}' style='color:#3987e5;font:13px system-ui'>"
                f"&#128196; open as PDF</a><br><br>" if pdf_name else "")
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<meta name='robots' content='noindex'><title>" + title +
            "</title></head><body style='background:#0d0d0d;color:#c3c2b7;"
            "font:13px/1.6 system-ui;padding:16px'>" + pdf_link +
            "<pre style='overflow-x:auto'>" + md + "</pre></body></html>")


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat report")
    p.add_argument("--event", required=True)
    p.add_argument("--session", required=True, choices=["p0", "q0", "r1", "r2"])
    p.add_argument("--series", default="f2", choices=["f2", "f3"])
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--html", type=Path)
    p.add_argument("--pdf", type=Path)
    args = p.parse_args(argv)

    db = Path(f"data/{'f2_2026' if args.series == 'f2' else 'f3_2026'}.sqlite") \
        if args.year == 2026 else \
        Path("data/f2.sqlite" if args.series == "f2" else "data/f3_2025.sqlite")
    pdf_dir = Path(f"data/{'pdfs' if args.series == 'f2' else 'pdfs-f3'}"
                   f"/{args.year}/{args.event}")

    if args.session == "p0":
        from f2strat.fp import analyze_fp, render_report
        try:
            md = render_report(analyze_fp(db, args.event),
                               f"{args.series.upper()} {args.event}", args.year)
        except KeyError:
            md = None
    elif args.session == "q0":
        md = quali_report(pdf_dir, args.series, args.event, args.year)
    else:
        md = race_report(db, args.series, args.event, args.session)
    if not md:
        print(f"no data yet for {args.series} {args.event} {args.session}")
        return 1
    out = Path(f"reports/{args.series}-{args.year}-{args.event}-{args.session}.md")
    out.parent.mkdir(exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(md[:800].encode("ascii", "replace").decode())  # console-safe preview
    print(f"\n[report] {out}")
    if args.pdf:
        ok = write_pdf(md, args.pdf, out.stem)
        print(f"[report] {args.pdf} ({'ok' if ok else 'FAILED'})")
    if args.html:
        args.html.parent.mkdir(exist_ok=True)
        pdf_name = args.pdf.name if args.pdf else None
        args.html.write_text(wrap_html(md, out.stem, pdf_name), encoding="utf-8")
        print(f"[report] {args.html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
