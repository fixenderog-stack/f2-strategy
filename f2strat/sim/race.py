"""Lap-wise race model + one-stop optimizer for F2 Feature races.

Model (Heilmeier-style, clean-room):
    laptime(lap) = base + fuel * lap + deg_compound * tyre_age (+ cold-tyre out-lap add)
Race time for a one-stop strategy with the stop at lap L:
    sum of stint-1 laps on compound A (ages 1..L) +
    pit loss + sum of stint-2 laps on compound B (ages 1..N-L)
F2 Feature constraints encoded: stop not before 6 laps completed (earliest
in-lap = lap 7 is NOT required — stopping ON lap 7 means 6 completed: window
starts at in-lap 7), both dry compounds mandatory, no refuelling.

`optimize` sweeps every legal stop lap for both compound orders and returns the
full sensitivity curve — the flat region IS the pit window.

`validate` replays every 2025 Feature race: fits deg from the race's own laps,
asks the sim for the optimal stop lap, and compares against what the top-5
finishers actually did (a consistency check of model arithmetic vs reality —
prediction skill needs pre-race data, which is the live tool's job).
"""

from __future__ import annotations

import sqlite3
import statistics
from pathlib import Path

OUTLAP_PENALTY = 2.0   # s, cold tyres (no warmers in F2) — first flying lap add
# Art. 38.9: no mandatory stop until 6 laps completed. In the FIA documents the
# stop's LAP label = laps completed at pit entry, and legal stops labelled lap 6
# appear across events (Imola/Spielberg/Melbourne) -> earliest legal in-lap
# LABEL is 6, i.e. stop_lap ranges from EARLIEST_STOP_LAP.
MIN_LAPS_BEFORE_STOP = 6
EARLIEST_STOP_LAP = 6


def strategy_time(n_laps: int, base: float, fuel: float, pit_loss: float,
                  deg_a: float, deg_b: float, stop_lap: int) -> float:
    """Total race time for a one-stop: stint A = laps 1..stop_lap (in-lap
    included), stint B = stop_lap+1..n_laps. Tyre age starts at 1 per stint."""
    t = 0.0
    for lap in range(1, n_laps + 1):
        if lap <= stop_lap:
            age, deg = lap, deg_a
        else:
            age, deg = lap - stop_lap, deg_b
            if age == 1:
                t += OUTLAP_PENALTY
        t += base + fuel * lap + deg * age
    return t + pit_loss


def optimize(n_laps: int, base: float, fuel: float, pit_loss: float,
             deg_prime: float, deg_option: float) -> dict:
    """Sweep all legal stop laps x both compound orders."""
    first = EARLIEST_STOP_LAP               # earliest legal in-lap label
    last = n_laps - 1                       # not the last lap
    curves = {}
    best = None
    for order, (d1, d2) in {
        "option->prime": (deg_option, deg_prime),
        "prime->option": (deg_prime, deg_option),
    }.items():
        curve = {L: round(strategy_time(n_laps, base, fuel, pit_loss, d1, d2, L), 3)
                 for L in range(first, last + 1)}
        curves[order] = curve
        L_opt = min(curve, key=curve.get)
        if best is None or curve[L_opt] < best["time_s"]:
            best = {"order": order, "stop_lap": L_opt, "time_s": curve[L_opt]}
    # pit window = laps within 1s of optimum on the winning order
    win = curves[best["order"]]
    window = [L for L, t in win.items() if t - best["time_s"] <= 1.0]
    best["window_1s"] = (min(window), max(window))
    best["curves"] = curves
    return best


# --------------------------------------------------------------------------- #
# validation vs 2025 feature races
# --------------------------------------------------------------------------- #

def validate(db: Path) -> None:
    from f2strat.models.fit import fit_session, load_session

    con = sqlite3.connect(db)
    print(f"{'event':<18s} {'laps':>4s} {'deg1':>6s} {'deg2':>6s} {'pitloss':>7s} "
          f"{'sim opt':>7s} {'window(1s)':>10s} {'top5 actual':>11s} {'verdict':>8s}")
    for (event,) in con.execute(
            "SELECT event FROM sessions WHERE session_code='r2' ORDER BY round"):
        r = fit_session(con, event, "r2")
        f, p = r["fit"], r["pit"]
        if not f["ok"] or p["pit_loss_median_s"] is None:
            print(f"{event:<18s}   -- skipped ({'no fit' if not f['ok'] else 'no green-flag stops'})")
            continue
        sid, laps, stops = load_session(con, event, "r2")
        n_laps = max(max(cl) for cl in laps.values())
        # per-stint-index deg medians ~ compound A (start) vs compound B
        d1s = [s["deg_s_per_lap"] for s in f["stints"] if s["stint"] == 1]
        d2s = [s["deg_s_per_lap"] for s in f["stints"] if s["stint"] == 2]
        if not d1s or not d2s:
            print(f"{event:<18s}   -- skipped (missing stint fits)")
            continue
        deg1, deg2 = statistics.median(d1s), statistics.median(d2s)
        # base pace: median clean early-stint-1 pace minus fuel/deg terms
        fuel = f["fuel_slope_s_per_lap"]
        sc = set(r["sc_laps"])
        ref = []
        for car, cl in laps.items():
            for lap, row in cl.items():
                if 2 <= lap <= 6 and lap not in sc and not row["pit"]:
                    ref.append(row["t"] - fuel * lap - deg1 * lap)
        if len(ref) < 10:
            print(f"{event:<18s}   -- skipped (no clean early laps: SC start)")
            continue
        base = statistics.median(ref)

        res = optimize(n_laps, base, fuel, p["pit_loss_median_s"], deg1, deg2)
        # actual stops of the top-5 classified (by final-lap position)
        final = {car: cl[max(cl)]["pos"] for car, cl in laps.items()
                 if max(cl) == n_laps}
        top5 = [car for car, pos in sorted(final.items(), key=lambda x: x[1])[:5]]
        actual = sorted(stops.get(c, [None])[0] for c in top5 if stops.get(c))
        # SC-affected races: actual stops cluster on SC laps, not the deg optimum
        sc_stop = any(a in sc or (a and a + 1 in sc) for a in actual if a)
        lo, hi = res["window_1s"]
        med_actual = statistics.median(actual) if actual else None
        verdict = "-"
        if med_actual is not None:
            if lo - 2 <= med_actual <= hi + 2:
                verdict = "OK"       # free-track optimum matches reality
            elif sc_stop:
                verdict = "SC"       # stops taken under/around SC — cheap-stop regime
            elif med_actual <= MIN_LAPS_BEFORE_STOP + 3:
                verdict = "EARLY"    # undercut-equilibrium rush at window opening
                                     # (track position > free-track time: Phase-3 scope)
            else:
                verdict = "MISS"
        print(f"{event:<18s} {n_laps:>4d} {deg1:>6.3f} {deg2:>6.3f} "
              f"{p['pit_loss_median_s']:>7.1f} {res['stop_lap']:>7d} "
              f"{f'{lo}-{hi}':>10s} {str(actual):>11s} {verdict:>8s}")
    con.close()


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat sim")
    p.add_argument("--validate", action="store_true",
                   help="replay 2025 feature races: sim optimum vs actual stops")
    p.add_argument("--db", type=Path, default=Path("data/f2.sqlite"))
    p.add_argument("--laps", type=int, help="race length for a manual run")
    p.add_argument("--base", type=float, help="base laptime s")
    p.add_argument("--fuel", type=float, default=-0.09)
    p.add_argument("--pitloss", type=float, default=35.0)
    p.add_argument("--deg-prime", type=float, default=0.05)
    p.add_argument("--deg-option", type=float, default=0.15)
    args = p.parse_args(argv)

    if args.validate:
        validate(args.db)
        return 0
    if not (args.laps and args.base):
        print("manual run needs --laps and --base (or use --validate)")
        return 2
    res = optimize(args.laps, args.base, args.fuel, args.pitloss,
                   args.deg_prime, args.deg_option)
    curves = res.pop("curves")
    print(res)
    for order, curve in curves.items():
        best = min(curve.values())
        line = " ".join(f"{L}:{t - best:+.1f}" for L, t in sorted(curve.items()))
        print(f"  {order}: {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
