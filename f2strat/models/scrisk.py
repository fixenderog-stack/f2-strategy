"""Per-GP safety-car likelihood from our own historical race data.

For every parsed race (features AND sprints — both sample the same track's
risk), SC laps come from the field-median detector (`slow_laps`); consecutive
SC laps group into PHASES. Runs confined to lap 1 are dropped (standing-start
compression, not an SC). Track rates are shrunk toward the series-wide mean
(adds M_PSEUDO pseudo-races at the global rate) so a track seen twice does not
read as 0% or 100%. Poisson model:

    rate  = SC phases per race (shrunk)
    p_race = 1 - exp(-rate)              chance of >=1 SC in a race
    hazard = rate / median race laps     per-lap chance of a new SC phase
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from pathlib import Path

from f2strat.models.fit import load_session, slow_laps

M_PSEUDO = 2.0   # shrinkage weight, in races

# F3 races run the same weekends on the same circuits — they sample the same
# track's SC risk, so pool them into the priors when the DBs exist.
EXTRA_DBS = [Path("data/f3_2025.sqlite"), Path("data/f3_2026.sqlite")]

# the same circuit appears under different event slugs across seasons
_ALIAS = {"monte-carlo": "monaco"}


def canon(event: str) -> str:
    return _ALIAS.get(event, event)


def _phases(sc: set[int]) -> int:
    runs, n = 0, 0
    for lap in sorted(sc):
        if lap - 1 in sc:
            continue
        # start of a run; drop the pure lap-1 start artifact
        run = [lap]
        k = lap + 1
        while k in sc:
            run.append(k)
            k += 1
        if run == [1]:
            continue
        runs += 1
    return runs


def sc_stats(dbs: list[Path]) -> dict[str, dict]:
    """{event: {races, phases, sc_laps, p_race, hazard_per_lap, rate}} + '_global'."""
    per_track: dict[str, dict] = defaultdict(
        lambda: {"races": 0, "phases": 0, "sc_laps": 0, "laps": []})
    dbs = [d for d in dbs if d] + [d for d in EXTRA_DBS
                                   if d.exists() and d not in dbs]
    for db in dbs:
        if not db or not Path(db).exists():
            continue
        con = sqlite3.connect(db)
        for event, code in con.execute(
                "SELECT event, session_code FROM sessions "
                "WHERE session_code IN ('r1','r2')"):  # races only, not FP
            try:
                sid, laps, stops = load_session(con, event, code)
            except KeyError:
                continue
            sc = slow_laps(laps)
            t = per_track[canon(event)]
            t["races"] += 1
            t["phases"] += _phases(sc)
            t["sc_laps"] += len(sc - {1})
            t["laps"].append(max(max(cl) for cl in laps.values()))
        con.close()

    tot_races = sum(t["races"] for t in per_track.values())
    tot_phases = sum(t["phases"] for t in per_track.values())
    g_rate = tot_phases / tot_races if tot_races else 0.7

    out = {"_global": {"races": tot_races, "phases": tot_phases,
                       "rate": round(g_rate, 2),
                       "p_race": round(1 - math.exp(-g_rate), 2)}}
    for ev, t in per_track.items():
        rate = (t["phases"] + M_PSEUDO * g_rate) / (t["races"] + M_PSEUDO)
        med_laps = sorted(t["laps"])[len(t["laps"]) // 2] if t["laps"] else 35
        out[ev] = {
            "races": t["races"], "phases": t["phases"], "sc_laps": t["sc_laps"],
            "rate": round(rate, 2),
            "p_race": round(1 - math.exp(-rate), 2),
            "hazard_per_lap": round(rate / med_laps, 4),
        }
    return out


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat sc-risk")
    p.add_argument("--db", type=Path, action="append",
                   default=None, help="lap DB (repeatable)")
    args = p.parse_args(argv)
    dbs = args.db or [Path("data/f2.sqlite"), Path("data/f2_2026.sqlite")]
    stats = sc_stats(dbs)
    g = stats.pop("_global")
    print(f"series-wide: {g['phases']} SC phases in {g['races']} races "
          f"-> {g['rate']:.2f}/race, P(SC)={g['p_race']:.0%}\n")
    print(f"{'track':<20s} {'races':>5s} {'phases':>6s} {'SClaps':>6s} "
          f"{'rate':>5s} {'P(SC)':>6s} {'hazard/lap':>10s}")
    for ev, t in sorted(stats.items(), key=lambda x: -x[1]["rate"]):
        print(f"{ev:<20s} {t['races']:>5d} {t['phases']:>6d} {t['sc_laps']:>6d} "
              f"{t['rate']:>5.2f} {t['p_race']:>6.0%} {t['hazard_per_lap']:>10.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
