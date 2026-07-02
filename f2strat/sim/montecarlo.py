"""Monte Carlo race simulation for strategy robustness (Heilmeier-style).

Implements the probabilistic effects of the Monte Carlo race-simulation
literature, every one calibrated from OUR parsed data rather than hand-tuned:

  lap-time noise      per driver: sigma from their measured clean-lap MAD
  start performance   per driver: lap-1 position shuffle from measured start_avg
  pit-time noise      sigma of the pit-stop transit durations (pitstopsummary)
  SC phases           per-track per-lap hazard (scrisk), phase LENGTHS sampled
                      from the empirical distribution of all parsed phases,
                      SC pace factor measured from SC vs green lap medians,
                      field COMPRESSION at the restart (the cheap-stop physics)
  retirements         per-car-lap hazard measured from cars that vanish early
  overtaking/traffic  lap-wise: passing needs a pace edge (OT_THRESH), else the
                      follower sits in the train at MIN_DIST; duel time losses
  rival strategies    each rival's stop lap sampled around their measured habit;
                      SC-reaction propensity from their measured SC-stop share

A STRATEGY for our car = (target stop lap, react-to-SC yes/no). The output is
the distribution of finishing POSITIONS over n sims — expected F2 feature
points, P(win/podium/top-10), p5..p95 band — the literature's core message:
pick the strategy that is ROBUST in position terms, not fastest on paper.
"""

from __future__ import annotations

import math
import random
import sqlite3
import statistics
from pathlib import Path

from f2strat.models.fit import load_session, slow_laps
from f2strat.models.scrisk import canon, sc_stats
from f2strat.sim.race import EARLIEST_STOP_LAP, OUTLAP_PENALTY
from f2strat.sim.replay import _track_priors

FUEL = -0.09
OT_THRESH = 0.8      # fallback pass threshold when the track has no TUM params
MIN_DIST = 0.5       # s train spacing (TUM RACE_PARS min_t_dist)
DUEL_LOSS = 0.3      # s lost in a passing duel (TUM t_duel / t_overtake_loser)
POINTS = [25, 18, 15, 12, 10, 8, 6, 4, 2, 1]

_TUM_PARAMS = Path(__file__).resolve().parents[2] / "resources" / "tum_overtake_params.json"


def track_ot_thresh(event: str) -> float:
    """Per-track pace edge needed to pass, from the TUM-fitted F1 values with
    the DRS effect applied (F2 runs F1-style DRS): t_gap_overtake + t_drseffect.
    Silverstone ~0.86s ... Monaco ~3.5s. Falls back to OT_THRESH."""
    try:
        import json
        tracks = json.loads(_TUM_PARAMS.read_text())["tracks"]
        t = tracks.get(canon(event))
        if t and t.get("t_gap_overtake") is not None:
            return max(0.4, t["t_gap_overtake"] + (t.get("t_drseffect") or 0.0))
    except (OSError, ValueError, KeyError):
        pass
    return OT_THRESH


# --------------------------------------------------------------------------- #
# calibration from the DBs
# --------------------------------------------------------------------------- #

def calibrate_stochastics(dbs: list[Path]) -> dict:
    """Global stochastic parameters measured across every parsed race."""
    phase_lengths: list[int] = []
    sc_factors: list[float] = []
    retire_rates: list[float] = []
    pit_sigmas: list[float] = []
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
            n_laps = max(max(cl) for cl in laps.values())
            sc = slow_laps(laps)
            greens = [r["t"] for cl in laps.values() for lap, r in cl.items()
                      if lap not in sc and not r["pit"] and lap != 1]
            scs = [r["t"] for cl in laps.values() for lap, r in cl.items()
                   if lap in sc and not r["pit"]]
            if greens and scs:
                sc_factors.append(statistics.median(scs)
                                  / statistics.median(greens))
            run = 0
            for lap in range(1, n_laps + 2):
                if lap in sc:
                    run += 1
                elif run:
                    if not (run == 1 and lap - 1 == 1):
                        phase_lengths.append(run)
                    run = 0
            n_cars = len(laps)
            retired = sum(1 for cl in laps.values() if max(cl) < n_laps - 2)
            retire_rates.append(retired / (n_cars * n_laps))
            durs = [d for (d,) in con.execute(
                "SELECT duration_s FROM pitstops WHERE session_id=? "
                "AND duration_s IS NOT NULL", (sid,))]
            if len(durs) >= 6:
                med = statistics.median(durs)
                clean = [d for d in durs if d < med + 10]
                if len(clean) >= 6:
                    pit_sigmas.append(statistics.pstdev(clean))
        con.close()
    return {
        "phase_lengths": phase_lengths or [3, 4, 5],
        "sc_factor": statistics.median(sc_factors) if sc_factors else 1.35,
        "retire_per_carlap": statistics.median(retire_rates) if retire_rates else 0.003,
        "pit_sigma": min(2.5, statistics.median(pit_sigmas)) if pit_sigmas else 1.2,
    }


def build_field(db: Path, prior_db: Path | None, event: str,
                profiles: dict, grid_override: dict[int, int] | None = None) -> dict:
    """Field + track parameters for the event (pre-race state)."""
    con = sqlite3.connect(db)
    row = con.execute("SELECT id FROM sessions WHERE event=? AND session_code='r2'",
                      (event,)).fetchone()
    drivers, grid, n_laps = {}, {}, None
    if row:
        sid = row[0]
        drivers = {c: d for c, d in con.execute(
            "SELECT car, driver FROM drivers WHERE session_id=?", (sid,))}
        grid = {c: g for c, g, _ in con.execute(
            "SELECT car, grid_pos, quali_best_s FROM grid WHERE session_id=?", (sid,))}
        n_laps = con.execute("SELECT MAX(lap) FROM laps WHERE session_id=?",
                             (sid,)).fetchone()[0]
    if not drivers:
        # future event: field + car numbers from the season's LATEST race
        last = con.execute(
            "SELECT id FROM sessions WHERE session_code='r2' "
            "ORDER BY round DESC LIMIT 1").fetchone()
        if last:
            drivers = {c: d for c, d in con.execute(
                "SELECT car, driver FROM drivers WHERE session_id=?", (last[0],))}
        else:
            drivers = {i + 1: name for i, name in enumerate(profiles)}
    con.close()
    (d1, d2), pit_loss = _track_priors(event, prior_db or db)
    # base green pace from the prior year's race at this track (or this one)
    base = None
    for src in (prior_db, db):
        if src is None or not Path(src).exists():
            continue
        try:
            c2 = sqlite3.connect(src)
            sid2, laps2, _ = load_session(c2, event, "r2")
            sc2 = slow_laps(laps2)
            greens = [r["t"] for cl in laps2.values() for lap, r in cl.items()
                      if lap not in sc2 and not r["pit"] and lap != 1]
            c2.close()
            if len(greens) > 50:
                base = statistics.median(greens)
                if n_laps is None:
                    n_laps = max(max(cl) for cl in laps2.values())
                break
        except KeyError:
            continue
    if base is None:
        base = 100.0
    if grid_override:
        grid = {c: p for c, p in grid_override.items() if c in drivers}
    if not grid:  # unknown grid: pace order from profiles
        order = sorted(drivers, key=lambda c: (profiles.get(drivers[c], {})
                                               .get("pace_delta") or 0.5))
        grid = {c: i + 1 for i, c in enumerate(order)}
    return {"drivers": drivers, "grid": grid, "n_laps": n_laps or 33,
            "base": base, "deg": (d1, d2), "pit_loss": pit_loss,
            "ot_thresh": track_ot_thresh(event)}


# --------------------------------------------------------------------------- #
# one simulated race
# --------------------------------------------------------------------------- #

def run_race(field: dict, stoch: dict, sc_risk: dict, profiles: dict,
             our_car: int, policy: dict, rng: random.Random) -> int | None:
    """Simulate one race; return our finishing position (None = retired)."""
    drivers, grid = field["drivers"], field["grid"]
    n_laps, base = field["n_laps"], field["base"]
    d1, d2 = field["deg"]
    pit_loss = field["pit_loss"]
    hazard = (sc_risk or {}).get("hazard_per_lap", 0.04)
    ot = field.get("ot_thresh", OT_THRESH)
    cars = list(drivers)

    def prof(c):
        return profiles.get(drivers[c], {})

    # per-car state
    pace = {c: (prof(c).get("pace_delta") if prof(c).get("pace_delta")
                is not None else 0.4) for c in cars}
    sigma = {c: 1.4826 * (prof(c).get("consistency") or 0.7) for c in cars}
    # rival stop targets from their measured habit; ours from the policy
    target, react = {}, {}
    for c in cars:
        if c == our_car:
            target[c] = policy["target"]
            react[c] = policy.get("react_sc", True)
        else:
            habit = prof(c).get("stop_lap") or 8.0
            target[c] = max(EARLIEST_STOP_LAP,
                            min(n_laps - 2, round(rng.gauss(habit, 1.5))))
            react[c] = rng.random() < ((prof(c).get("sc_stop_pct") or 30) / 100 + 0.3)

    # lap-1: grid spacing + start-performance shuffle
    start_key = {c: grid.get(c, 20) - (prof(c).get("start_avg") or 0)
                 + rng.gauss(0, 1.3) for c in cars}
    order = sorted(cars, key=lambda c: start_key[c])
    cum = {}
    t0 = base + 4.0
    for i, c in enumerate(order):
        cum[c] = t0 + i * max(0.35, rng.gauss(1.0, 0.3))
    stopped = {c: False for c in cars}
    alive = {c: True for c in cars}
    sc_left = 0

    for lap in range(2, n_laps + 1):
        # SC deployment / progression
        if sc_left == 0 and rng.random() < hazard:
            sc_left = rng.choice(stoch["phase_lengths"])
        sc_now = sc_left > 0

        raw = {}
        for c in cars:
            if not alive[c]:
                continue
            if rng.random() < stoch["retire_per_carlap"]:
                alive[c] = False
                if sc_left == 0 and rng.random() < 0.35:
                    sc_left = rng.choice(stoch["phase_lengths"])
                continue
            age = lap - 0 if not stopped[c] else lap - stopped[c]
            deg = d1 if not stopped[c] else d2
            lt = (base + pace[c] + FUEL * lap + deg * age
                  + rng.gauss(0, sigma[c]))
            if sc_now:
                lt = base * stoch["sc_factor"] + rng.gauss(0, 0.8)
            # pit decision (one-stop: mandatory window from lap 6)
            do_pit = False
            if not stopped[c] and lap >= EARLIEST_STOP_LAP and lap < n_laps:
                if sc_now and react[c]:
                    do_pit = True
                elif lap >= target[c] and not sc_now:
                    do_pit = True
            if do_pit:
                lt += pit_loss + rng.gauss(0, stoch["pit_sigma"]) \
                      + (OUTLAP_PENALTY if not sc_now else 0)
                stopped[c] = lap
            raw[c] = cum[c] + lt

        # overtaking / train constraint, in raw arrival order
        live = sorted(raw, key=lambda c: raw[c])
        adj = {}
        for i, c in enumerate(live):
            t = raw[c]
            if i > 0:
                ahead = live[i - 1]
                # if c arrives right behind and had no pace edge, hold in train
                gap_prev = cum[c] - cum[ahead]
                if 0 < gap_prev and t < adj[ahead] + MIN_DIST:
                    prev_pace = raw[ahead] - cum[ahead]
                    my_pace = raw[c] - cum[c]
                    if prev_pace - my_pace < ot:
                        t = adj[ahead] + MIN_DIST
                    else:
                        t = max(t, adj[ahead] - 0.1) + DUEL_LOSS
            adj[c] = t
        cum.update(adj)

        # SC compression at the end of each SC lap (pack up, 1s spacing)
        if sc_now:
            sc_left -= 1
            packed = sorted((c for c in cars if alive[c]), key=lambda c: cum[c])
            lead = cum[packed[0]]
            for i, c in enumerate(packed):
                cum[c] = lead + i * 1.0

    # anyone who never stopped: +30s penalty (Art. 38.9)
    for c in cars:
        if alive[c] and not stopped[c]:
            cum[c] += 30.0
    if not alive[our_car]:
        return None
    final = sorted((c for c in cars if alive[c]), key=lambda c: cum[c])
    return final.index(our_car) + 1


# --------------------------------------------------------------------------- #
# strategy sweep
# --------------------------------------------------------------------------- #

def evaluate(db: Path, prior_db: Path | None, event: str, our_car: int,
             targets: list[int] | None = None, sims: int = 600,
             seed: int = 2026, grid_override: dict[int, int] | None = None) -> list[dict]:
    from f2strat.rivals import profile_season
    profiles = profile_season(db)
    stoch = calibrate_stochastics([db, prior_db])
    risk = sc_stats([db, prior_db]).get(canon(event))
    field = build_field(db, prior_db, event, profiles, grid_override)
    n_laps = field["n_laps"]
    targets = targets or sorted({EARLIEST_STOP_LAP, 8, 10, 12, 15, 18, 22,
                                 min(26, n_laps - 4)})
    policies = [{"target": t, "react_sc": True} for t in targets] + \
               [{"target": t, "react_sc": False} for t in (targets[0], targets[-1])]
    results = []
    for pol in policies:
        rng = random.Random(seed)
        pos, retired = [], 0
        for _ in range(sims):
            p = run_race(field, stoch, risk, profiles, our_car, pol, rng)
            if p is None:
                retired += 1
            else:
                pos.append(p)
        if not pos:
            continue
        pos.sort()
        pts = statistics.mean(POINTS[p - 1] if p <= 10 else 0 for p in pos)
        results.append({
            "target": pol["target"], "react_sc": pol["react_sc"],
            "exp_points": round(pts, 2),
            "mean_pos": round(statistics.mean(pos), 2),
            "p_win": round(sum(p == 1 for p in pos) / len(pos), 3),
            "p_podium": round(sum(p <= 3 for p in pos) / len(pos), 3),
            "p_points": round(sum(p <= 10 for p in pos) / len(pos), 3),
            "p5": pos[int(0.05 * len(pos))], "p95": pos[int(0.95 * len(pos))],
            "retired_pct": round(100 * retired / sims),
        })
    results.sort(key=lambda r: -r["exp_points"])
    return results


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat mc")
    p.add_argument("--db", type=Path, default=Path("data/f2_2026.sqlite"))
    p.add_argument("--prior-db", type=Path, default=Path("data/f2.sqlite"))
    p.add_argument("--event", required=True)
    p.add_argument("--car", type=int, default=6, help="our car number")
    p.add_argument("--sims", type=int, default=600)
    p.add_argument("--targets", type=int, nargs="*")
    args = p.parse_args(argv)

    res = evaluate(args.db, args.prior_db, args.event, args.car,
                   targets=args.targets, sims=args.sims)
    print(f"\nMC strategy sweep — {args.event}, car #{args.car}, "
          f"{args.sims} sims/policy (position-robustness ranking)\n")
    print(f"{'target':>6s} {'reactSC':>7s} {'E[pts]':>7s} {'meanPos':>8s} "
          f"{'P(win)':>7s} {'P(pod)':>7s} {'P(pts)':>7s} {'p5':>3s} {'p95':>4s} {'DNF%':>5s}")
    for r in res:
        print(f"{r['target']:>6d} {str(r['react_sc']):>7s} {r['exp_points']:>7.2f} "
              f"{r['mean_pos']:>8.2f} {r['p_win']:>7.1%} {r['p_podium']:>7.1%} "
              f"{r['p_points']:>7.1%} {r['p5']:>3d} {r['p95']:>4d} {r['retired_pct']:>5d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
