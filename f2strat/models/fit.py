"""Fit tyre-degradation and pit-loss parameters from the lap database.

Method (Heilmeier lap-wise model + the pit-reset identifiability trick):
    laptime(car, lap) = base_car + fuel * lap + deg_stint * tyre_age + noise
Fuel load falls monotonically with RACE lap while tyre age RESETS at each stop,
so with two or more stints the fuel slope and the deg slopes separate in one
least-squares fit (F2 has no refuelling — fuel is not a strategy lever, but it
must be removed from the observed slope or deg is overestimated).

Lap filtering: SC/VSC/red laps (field-median based), lap 1, in-laps (PIT flag),
out-laps, and per-stint outliers (traffic, mistakes) are excluded.

Pit loss (per track): for each green-flag stop,
    loss = t_inlap + t_outlap - 2 * clean_pace(car around the stop)
i.e. the time lost on the two affected laps versus running through. Median over
stops = the number the strategy sim uses. The pitstopsummary transit duration
(pit entry -> exit) is reported alongside as a sanity reference.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from pathlib import Path

import numpy as np

SC_FACTOR = 1.15        # lap is SC/slow if field median > factor * green reference
OUTLIER_FACTOR = 1.10   # clean-lap cut inside a stint vs stint median
MIN_STINT_CLEAN = 4     # stints shorter than this (clean laps) are not fitted

# Fuel-burn lap-time benefit, s per lap (negative = faster as fuel burns).
# In a single-stint race tyre age == race lap, so fuel and deg are perfectly
# collinear and CANNOT be fitted jointly — the fuel slope is then FIXED to this
# prior. Value = median of the joint fits on the identifiable multi-stint 2025
# feature races (sakhir/imola/spielberg/yas/monza/budapest/lusail: -0.08..-0.10).
#
# Physics cross-check (2026-07-02): no consumption figure exists in the regs —
# the 2026 FIA F2 Technical Regulations (resources/f2_2026_technical.pdf) only
# set min mass 793 kg without fuel; the official spec (fiaformula2.com car page)
# gives the FT5 tank as 125 L (~92 kg) and 795 kg min with driver. A feature
# (~170 km, ~33 laps) on a sub-tank load => burn <= ~2.8 kg/lap; at the published
# ~0.03 s/kg/lap mass sensitivity (TUM race-simulation params) the fuel effect
# is <= ~0.085 s/lap. -0.09 therefore = fuel effect near its physical ceiling
# plus a small track-evolution share; it cannot be MOSTLY evolution.
FUEL_PRIOR = -0.09
MIN_MULTI_STINT_CARS = 4  # joint fuel fit needs at least this many 2+-stint cars


# --------------------------------------------------------------------------- #
# session data access
# --------------------------------------------------------------------------- #

def load_session(con: sqlite3.Connection, event: str, sess: str):
    sid = con.execute(
        "SELECT id FROM sessions WHERE event=? AND session_code=?",
        (event, sess)).fetchone()
    if not sid:
        raise KeyError(f"no session {event} {sess}")
    sid = sid[0]
    laps = {}
    for car, lap, pos, laptime, pit, gap_s, gap_text in con.execute(
            "SELECT car, lap, pos, laptime_s, pit, gap_s, gap_text FROM laps"
            " WHERE session_id=?", (sid,)):
        laps.setdefault(car, {})[lap] = {"pos": pos, "t": laptime, "pit": pit,
                                         "gap_s": gap_s, "gap_text": gap_text}
    stops = {}
    for car, lap in con.execute(
            "SELECT car, lap FROM pitstops WHERE session_id=? ORDER BY lap", (sid,)):
        stops.setdefault(car, []).append(lap)
    return sid, laps, stops


def slow_laps(laps: dict) -> set[int]:
    """Race laps under SC/VSC/red — field median vs green reference."""
    per_lap: dict[int, list[float]] = {}
    for car_laps in laps.values():
        for lap, r in car_laps.items():
            if not r["pit"] and r["t"] is not None:
                per_lap.setdefault(lap, []).append(r["t"])
    medians = {lap: statistics.median(ts) for lap, ts in per_lap.items() if ts}
    if not medians:
        return set()
    green_ref = np.percentile(list(medians.values()), 25)
    return {lap for lap, m in medians.items() if m > SC_FACTOR * green_ref}


def stints(car_laps: dict, car_stops: list[int], sc: set[int]):
    """[(stint_no, [(race_lap, tyre_age, laptime), ...clean green laps])]."""
    max_lap = max(car_laps)
    bounds = [0] + sorted(car_stops) + [max_lap]
    out = []
    for s in range(len(bounds) - 1):
        start, end = bounds[s] + 1, bounds[s + 1]  # in-lap included as stint end
        rows = []
        for lap in range(start, end + 1):
            r = car_laps.get(lap)
            if r is None or r["pit"] or lap == 1 or lap in sc:
                continue
            if lap == start and s > 0:      # out-lap
                continue
            age = lap - start + 1           # tyre age within stint (out-lap = 1)
            rows.append((lap, age, r["t"]))
        if len(rows) >= 3:
            med = statistics.median(t for _, _, t in rows)
            rows = [x for x in rows if x[2] <= OUTLIER_FACTOR * med]
        out.append((s + 1, rows))
    return out


# --------------------------------------------------------------------------- #
# joint fuel + deg fit
# --------------------------------------------------------------------------- #

def fit_race(laps: dict, stops: dict, sc: set[int]) -> dict:
    """Pooled LS over all cars: per-car base + shared fuel slope + per-(car,stint)
    deg slope. Returns per-stint deg list + race-level aggregates."""
    rows = []           # (car_idx, stint_key_idx, lap, age, t)
    car_index: dict[int, int] = {}
    stint_index: dict[tuple, int] = {}
    stint_meta: dict[tuple, dict] = {}
    for car, car_laps in laps.items():
        for stint_no, srows in stints(car_laps, stops.get(car, []), sc):
            if len(srows) < MIN_STINT_CLEAN:
                continue
            ci = car_index.setdefault(car, len(car_index))
            key = (car, stint_no)
            si = stint_index.setdefault(key, len(stint_index))
            stint_meta[key] = {"n_clean": len(srows),
                               "laps": (srows[0][0], srows[-1][0])}
            for lap, age, t in srows:
                rows.append((ci, si, lap, age, t))
    if len(stint_index) < 2 or len(rows) < 20:
        return {"ok": False, "reason": f"too little clean data ({len(rows)} laps)"}

    # fuel is jointly identifiable only if enough cars have a pit-reset in age
    cars_multi = len({c for (c, s) in stint_index if s >= 2})
    n_c, n_s = len(car_index), len(stint_index)

    def solve(fit_fuel: bool):
        y = np.zeros(len(rows))
        if fit_fuel:
            A = np.zeros((len(rows), n_c + 1 + n_s))
            for i, (ci, si, lap, age, t) in enumerate(rows):
                A[i, ci] = 1.0
                A[i, n_c] = lap           # shared fuel slope
                A[i, n_c + 1 + si] = age  # per-stint deg slope
                y[i] = t
            deg_col0 = n_c + 1
        else:
            A = np.zeros((len(rows), n_c + n_s))
            for i, (ci, si, lap, age, t) in enumerate(rows):
                A[i, ci] = 1.0
                A[i, n_c + si] = age
                y[i] = t - FUEL_PRIOR * lap   # remove fuel effect with the prior
            deg_col0 = n_c
        coef, *_ = np.linalg.lstsq(A, y, rcond=None)
        resid = y - A @ coef
        keep = np.abs(resid) <= 2.5 * (resid.std() or 1.0)
        if keep.sum() >= 20 and keep.sum() < len(rows):
            coef, *_ = np.linalg.lstsq(A[keep], y[keep], rcond=None)
            resid = y[keep] - A[keep] @ coef
        fuel = float(coef[n_c]) if fit_fuel else FUEL_PRIOR
        degs = {key: float(coef[deg_col0 + si]) for key, si in stint_index.items()}
        return fuel, degs, resid, keep

    fit_fuel = cars_multi >= MIN_MULTI_STINT_CARS
    fuel, degs, resid, keep = solve(fit_fuel)
    # degenerate joint fits (red-flag races, SC-compressed stints, wet track
    # evolution) blow the fuel slope up — fall back to the prior
    if fit_fuel and abs(fuel - FUEL_PRIOR) > 0.3:
        fit_fuel = False
        fuel, degs, resid, keep = solve(False)
    per_stint = [
        {"car": car, "stint": s, "deg_s_per_lap": round(d, 4), **stint_meta[(car, s)]}
        for (car, s), d in sorted(degs.items())]
    return {
        "ok": True,
        "n_laps_fit": int(keep.sum()) if isinstance(keep, np.ndarray) else len(rows),
        "fuel_mode": "fitted" if fit_fuel else "prior",
        "n_multi_stint_cars": cars_multi,
        "fuel_slope_s_per_lap": round(fuel, 4),
        "deg_median_s_per_lap": round(float(np.median(list(degs.values()))), 4),
        "deg_p25": round(float(np.percentile(list(degs.values()), 25)), 4),
        "deg_p75": round(float(np.percentile(list(degs.values()), 75)), 4),
        "resid_std_s": round(float(resid.std()), 3),
        "stints": per_stint,
    }


# --------------------------------------------------------------------------- #
# pit loss
# --------------------------------------------------------------------------- #

def pit_loss(con: sqlite3.Connection, sid: int, laps: dict, stops: dict,
             sc: set[int]) -> dict:
    """Empirical green-flag pit loss (in-lap + out-lap excess) per stop."""
    losses = []
    for car, car_stops in stops.items():
        car_laps = laps.get(car, {})
        for stop_lap in car_stops:
            out_lap = stop_lap + 1
            if stop_lap in sc or out_lap in sc:
                continue  # cheap SC stop — different regime, excluded here
            t_in = car_laps.get(stop_lap, {}).get("t")
            t_out = car_laps.get(out_lap, {}).get("t")
            if t_in is None or t_out is None:
                continue
            # clean pace around the stop: nearest clean green laps both sides
            ref = [r["t"] for lap, r in car_laps.items()
                   if not r["pit"] and lap not in sc and lap != 1
                   and abs(lap - stop_lap) <= 6 and lap not in (stop_lap, out_lap)]
            if len(ref) < 3:
                continue
            base = statistics.median(ref)
            losses.append({"car": car, "lap": stop_lap,
                           "loss_s": round(t_in + t_out - 2 * base, 3)})
    transit = [r[0] for r in con.execute(
        "SELECT duration_s FROM pitstops WHERE session_id=?", (sid,))
        if r[0] is not None]  # synthesized stops (no pitstopsummary) lack durations
    return {
        "n_green_stops": len(losses),
        "pit_loss_median_s": round(statistics.median(
            [x["loss_s"] for x in losses]), 3) if losses else None,
        "pit_transit_median_s": round(statistics.median(transit), 3) if transit else None,
        "stops": losses,
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def fit_session(con: sqlite3.Connection, event: str, sess: str) -> dict:
    sid, laps, stops = load_session(con, event, sess)
    sc = slow_laps(laps)
    res = {"event": event, "session": sess,
           "sc_laps": sorted(sc),
           "fit": fit_race(laps, stops, sc),
           "pit": pit_loss(con, sid, laps, stops, sc)}
    return res


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat fit")
    p.add_argument("--db", type=Path, default=Path("data/f2.sqlite"))
    p.add_argument("--event")
    p.add_argument("--session", default="r2", choices=["r1", "r2"])
    p.add_argument("--all", action="store_true", help="season summary table")
    p.add_argument("--json", type=Path, help="write full result JSON here")
    args = p.parse_args(argv)

    con = sqlite3.connect(args.db)
    if args.all:
        print(f"{'event':<18s} {'sess':<4s} {'SC laps':>7s} {'fuel s/lap':>10s} {'mode':>6s} "
              f"{'deg med':>8s} {'deg p25':>8s} {'deg p75':>8s} {'pitloss':>8s} {'transit':>8s}")
        for event, sess in con.execute(
                "SELECT event, session_code FROM sessions ORDER BY round, session_code"):
            r = fit_session(con, event, sess)
            f, pl = r["fit"], r["pit"]
            if not f["ok"]:
                print(f"{event:<18s} {sess:<4s} {len(r['sc_laps']):>7d}   -- {f['reason']}")
                continue
            print(f"{event:<18s} {sess:<4s} {len(r['sc_laps']):>7d} "
                  f"{f['fuel_slope_s_per_lap']:>10.3f} {f['fuel_mode']:>6s} "
                  f"{f['deg_median_s_per_lap']:>8.3f} "
                  f"{f['deg_p25']:>8.3f} {f['deg_p75']:>8.3f} "
                  f"{str(pl['pit_loss_median_s']):>8s} {str(pl['pit_transit_median_s']):>8s}")
        return 0

    if not args.event:
        print("need --event or --all")
        return 2
    r = fit_session(con, args.event, args.session)
    print(json.dumps(r, indent=1))
    if args.json:
        args.json.write_text(json.dumps(r, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
