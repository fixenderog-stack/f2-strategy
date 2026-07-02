"""Free-practice analysis: the Friday long-run read for every car.

From the p0 session (every lap of every car):
  - flying laps: not pit in/out, not garage gaps (< 1.15x session best)
  - LONG RUNS: >=4 consecutive laps, each within 111% of the car's session best
    (45-minute F2 practice = mostly quali sims; genuine race runs are scarce)
  - per car: best lap (quali sim), best long-run pace, raw deg slope over the
    long runs (fuel load unknown -> labelled RAW, comparable car-to-car since
    everyone carries unknown-but-similar Friday fuel), laps done
  - field deltas for both one-lap and long-run pace

Writes data/fp_priors.json (this-weekend deg/base signal) and can render the
report for the site. CLI: python -m f2strat fp --event silverstone --db ...
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import statistics
from pathlib import Path

from f2strat.models.fit import load_session

RUN_MIN = 4          # laps for a long run
RUN_BAND = 1.11      # laps within this factor of the car's best count as a run
FLY_BAND = 1.15      # anything slower = out/in/garage/traffic, excluded


def _slope(pts):
    if len(pts) < 4:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return (sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
            if den else None)


def analyze_fp(db: Path, event: str) -> dict:
    con = sqlite3.connect(db)
    sid, laps, _ = load_session(con, event, "p0")
    drivers = {c: d for c, d in con.execute(
        "SELECT car, driver FROM drivers WHERE session_id=?", (sid,))}
    con.close()

    out = {}
    session_best = min(r["t"] for cl in laps.values()
                       for r in cl.values() if r["t"])
    for car, cl in laps.items():
        times = {lap: r["t"] for lap, r in sorted(cl.items()) if r["t"]}
        pits = {lap for lap, r in cl.items() if r["pit"]}
        if not times:
            continue
        best = min(times.values())
        if best > session_best * FLY_BAND:
            continue  # never set a representative lap (installation only)
        # long runs: consecutive laps inside the band, no pit laps
        runs, cur = [], []
        for lap in sorted(times):
            ok = (times[lap] <= best * RUN_BAND and lap not in pits
                  and lap - 1 not in pits)
            if ok and (not cur or lap == cur[-1][0] + 1):
                cur.append((lap, times[lap]))
            else:
                if len(cur) >= RUN_MIN:
                    runs.append(cur)
                cur = [(lap, times[lap])] if ok else []
        if len(cur) >= RUN_MIN:
            runs.append(cur)
        run_paces = [statistics.median(t for _, t in r) for r in runs]
        slopes = [s for r in runs
                  if (s := _slope([(i, t) for i, (_, t) in enumerate(r)]))
                  is not None and abs(s) < 1.0]
        out[car] = {
            "driver": drivers.get(car, f"#{car}"),
            "laps": len(times),
            "best": round(best, 3),
            "runs": [len(r) for r in runs],
            "longrun_pace": round(min(run_paces), 3) if run_paces else None,
            "deg_raw": round(statistics.median(slopes), 3) if slopes else None,
        }
    if not out:
        return {}
    field_best = min(v["best"] for v in out.values())
    lr = [v["longrun_pace"] for v in out.values() if v["longrun_pace"]]
    field_lr = statistics.median(lr) if lr else None
    for v in out.values():
        v["best_delta"] = round(v["best"] - field_best, 3)
        v["lr_delta"] = (round(v["longrun_pace"] - field_lr, 3)
                         if v["longrun_pace"] and field_lr else None)
    return out


def render_report(res: dict, event: str, year) -> str:
    lines = [f"# {event} {year} — Free Practice long-run analysis",
             f"generated {dt.datetime.now():%Y-%m-%d %H:%M} · runs = >={RUN_MIN} "
             f"consecutive laps within {RUN_BAND - 1:.0%} of own best · deg RAW (fuel unknown)\n",
             "| car | driver | laps | best | +best | long-run | +field | runs | deg raw s/lap |",
             "|---|---|---|---|---|---|---|---|---|"]
    order = sorted(res.items(),
                   key=lambda x: x[1].get("lr_delta") if x[1].get("lr_delta")
                   is not None else 9)
    for car, v in order:
        lr_d = "%+.3f" % v["lr_delta"] if v["lr_delta"] is not None else "-"
        lines.append(
            f"| {car} | {v['driver']} | {v['laps']} | {v['best']} "
            f"| +{v['best_delta']} | {v['longrun_pace'] or '-'} "
            f"| {lr_d} "
            f"| {'/'.join(map(str, v['runs'])) or '-'} | {v['deg_raw'] if v['deg_raw'] is not None else '-'} |")
    return "\n".join(lines)


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat fp")
    p.add_argument("--db", type=Path, default=Path("data/f2_2026.sqlite"))
    p.add_argument("--event", required=True)
    p.add_argument("--year", default="")
    p.add_argument("--html", type=Path, help="write report page here")
    args = p.parse_args(argv)
    try:
        res = analyze_fp(args.db, args.event)
    except KeyError:
        print(f"no practice session for {args.event} in {args.db}")
        return 1
    md = render_report(res, args.event, args.year)
    print(md)
    # this-weekend prior signal for the strategy model
    degs = [v["deg_raw"] for v in res.values() if v["deg_raw"] is not None]
    if degs:
        pri = Path("data/fp_priors.json")
        data = {}
        if pri.exists():
            try:
                data = json.loads(pri.read_text())
            except ValueError:
                pass
        data[args.event] = {"deg_fp_median": round(statistics.median(degs), 3),
                            "n_cars": len(degs),
                            "generated": dt.datetime.now().isoformat(timespec="minutes")}
        pri.write_text(json.dumps(data, indent=1))
        print(f"\n[fp] field deg (raw) median {statistics.median(degs):+.3f} s/lap "
              f"over {len(degs)} cars -> data/fp_priors.json")
    if args.html:
        args.html.write_text(
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<meta name='robots' content='noindex'><title>FP analysis</title>"
            "</head><body style='background:#0d0d0d;color:#c3c2b7;"
            "font:13px/1.6 system-ui;padding:16px'>"
            "<pre style='overflow-x:auto'>" + md + "</pre></body></html>",
            encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
