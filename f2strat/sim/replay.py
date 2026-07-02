"""Race-day smoke test: replay a historical race lap-by-lap as a live stream.

The strategy loop only ever sees laps 1..N (like live timing on Sunday) and its
outputs are scored against reality afterwards:

  1. GAP BOARD    — gaps computed from lap times only (what the live tool does
                    from timing frames) vs the official GAP column of the
                    history chart -> max/mean error.
  2. SC DETECTION — online SC-lap flagging (rolling green reference) vs the
                    offline full-race detection.
  3. PIT ADVICE   — at every lap, for each car yet to stop: remaining-race-time
                    optimum over legal stop laps, using ONLY deg fitted from
                    laps seen so far (fuel fixed to prior). Scored: was the
                    winner's actual stop inside the tool's window at the time?
                    Plus the SC cheap-stop alert (mandatory stop done under SC).
  4. UNDERCUT     — every actual stop where a rival sat <3s ahead: predict
                    whether the stopper emerges ahead once both have pitted,
                    compare with what actually happened -> hit rate.
"""

from __future__ import annotations

import sqlite3
import statistics
from pathlib import Path

from f2strat.models.fit import FUEL_PRIOR, SC_FACTOR, load_session, slow_laps
from f2strat.sim.race import EARLIEST_STOP_LAP, MIN_LAPS_BEFORE_STOP, OUTLAP_PENALTY

UNDERCUT_RANGE_S = 3.0   # rival within this gap ahead = undercut candidate


# --------------------------------------------------------------------------- #
# live-view state (knows nothing beyond lap N)
# --------------------------------------------------------------------------- #

class LiveView:
    def __init__(self, laps: dict, stops: dict):
        self._laps = laps          # full data, but access is truncated by now()
        self._stops = stops
        self.n = 0

    def advance(self):
        self.n += 1

    def car_laps(self, car, upto=None):
        upto = upto or self.n
        return {lap: r for lap, r in self._laps.get(car, {}).items() if lap <= upto}

    def cum_time(self, car, upto=None):
        cl = self.car_laps(car, upto)
        return sum(r["t"] for r in cl.values()), len(cl)

    def stops_done(self, car):
        return [l for l in self._stops.get(car, []) if l <= self.n]

    def cars(self):
        return [c for c in self._laps if any(l <= self.n for l in self._laps[c])]

    # -- online SC detection (retrospective) --------------------------------- #
    def slow_so_far(self) -> set[int]:
        """SC/slow laps among laps 1..n, re-classified every lap against the
        fastest field-median seen so far — so the opening laps of an SC start
        get flagged as soon as the first green laps establish a reference."""
        per_lap: dict[int, list[float]] = {}
        for c in self._laps.values():
            for lap, r in c.items():
                if lap <= self.n and not r["pit"]:
                    per_lap.setdefault(lap, []).append(r["t"])
        med = {lap: statistics.median(v) for lap, v in per_lap.items()
               if len(v) >= 3}
        if not med:
            return set()
        ref = min(med.values())
        return {lap for lap, m in med.items() if m > SC_FACTOR * ref}

    def sc_now(self) -> bool:
        return self.n in self.slow_so_far()

    # -- rolling deg fit (per stint index, clean laps seen so far) ---------- #
    def deg_estimate(self) -> dict:
        """{stint_index: (median_slope, n_cars_supporting)}"""
        slow = self.slow_so_far()   # SC laps poison deg slopes — exclude them
        by_stint: dict[int, list[float]] = {}
        for car in self._laps:
            bounds = [0] + self.stops_done(car)
            for s, start in enumerate(bounds):
                end = bounds[s + 1] if s + 1 < len(bounds) else self.n
                pts = []
                for lap in range(start + 1, end + 1):
                    r = self.car_laps(car).get(lap)
                    if r is None or r["pit"] or lap == 1 or lap in slow \
                            or (lap == start + 1 and s > 0):
                        continue
                    pts.append((lap - start, r["t"] - FUEL_PRIOR * lap))
                if len(pts) >= 5:
                    med = statistics.median(t for _, t in pts)
                    pts = [(a, t) for a, t in pts if t <= 1.10 * med]
                if len(pts) >= 5:
                    xs = [a for a, _ in pts]
                    ys = [t for _, t in pts]
                    mx, my = statistics.mean(xs), statistics.mean(ys)
                    den = sum((x - mx) ** 2 for x in xs)
                    if den > 0:
                        by_stint.setdefault(s + 1, []).append(
                            sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den)
        return {s: (statistics.median(v), len(v)) for s, v in by_stint.items() if v}


# --------------------------------------------------------------------------- #
# pit advice with data-so-far
# --------------------------------------------------------------------------- #

MIN_DEG_SUPPORT = 4   # cars backing an online deg slope before we trust it


def advise_window(view: LiveView, n_laps: int, pit_loss: float, base: float,
                  prior: tuple[float, float] = (0.10, 0.12)) -> tuple[int, int] | None:
    """Recommended stop-lap window (1s-flat). Early in the race the online deg
    fit is dominated by warm-up/evolution noise, so each stint's slope falls
    back to the track PRIOR (last year's fit) until enough cars support it —
    the live tool's pre-race-model-then-update behaviour."""
    deg = view.deg_estimate()

    def pick(stint, default):
        v = deg.get(stint)
        return v[0] if v and v[1] >= MIN_DEG_SUPPORT else default

    d1 = pick(1, prior[0])
    d2 = pick(2, prior[1])
    first = max(EARLIEST_STOP_LAP, view.n + 1)
    if first >= n_laps:
        return None
    def total(L):
        t = pit_loss + OUTLAP_PENALTY
        for lap in range(1, n_laps + 1):
            age, d = (lap, d1) if lap <= L else (lap - L, d2)
            t += base + FUEL_PRIOR * lap + d * age
        return t
    curve = {L: total(L) for L in range(first, n_laps)}
    best = min(curve.values())
    win = [L for L, t in curve.items() if t - best <= 1.0]
    return (min(win), max(win))


# --------------------------------------------------------------------------- #
# the replay
# --------------------------------------------------------------------------- #

def _track_priors(event: str, prior_db: Path | None) -> tuple[tuple[float, float], float]:
    """(deg_prior_stint1, deg_prior_stint2), pit_loss — from last season's fit
    of the same event if available (the live tool's pre-race model)."""
    deg, pit = (0.10, 0.12), 35.0
    if prior_db and prior_db.exists():
        try:
            from f2strat.models.fit import fit_session
            con = sqlite3.connect(prior_db)
            r = fit_session(con, event, "r2")
            con.close()
            if r["fit"]["ok"]:
                d1 = [s["deg_s_per_lap"] for s in r["fit"]["stints"] if s["stint"] == 1]
                d2 = [s["deg_s_per_lap"] for s in r["fit"]["stints"] if s["stint"] == 2]
                if d1 and d2:
                    cand = (statistics.median(d1), statistics.median(d2))
                    # wet / red-flag / SC-compressed races produce absurd stint
                    # fits (Silverstone 2025 wet: stint-2 "deg" 2.2 s/lap) —
                    # only accept physically plausible dry-deg priors
                    if all(-0.02 <= d <= 0.40 for d in cand):
                        deg = cand
            if r["pit"]["pit_loss_median_s"]:
                pit = r["pit"]["pit_loss_median_s"]
        except KeyError:
            pass  # event not in the prior season
    return deg, pit


def team_cars(con: sqlite3.Connection, sid: int, pattern: str) -> list[int]:
    return [c for (c,) in con.execute(
        "SELECT car FROM drivers WHERE session_id=? AND team LIKE ? ORDER BY car",
        (sid, f"%{pattern}%"))]


def replay(db: Path, event: str, quiet: bool = False,
           prior_db: Path | None = None, team: str | None = None) -> dict:
    con = sqlite3.connect(db)
    sid, laps, stops = load_session(con, event, "r2")
    n_laps = max(max(cl) for cl in laps.values())
    sc_offline = slow_laps(laps)

    prior_deg, pit_loss = _track_priors(event, prior_db)

    advisor = None
    team_flags: list[dict] = []
    tcars: list[int] = []
    if team:
        from f2strat.strategy import TeamAdvisor
        tcars = team_cars(con, sid, team)

    view = LiveView(laps, stops)
    if team and tcars:
        from f2strat.models.scrisk import canon, sc_stats
        from f2strat.rivals import profile_season
        from f2strat.strategy import TeamAdvisor
        prof_by_name = profile_season(db)
        car_prof = {c: prof_by_name.get(d, {}) for c, d in con.execute(
            "SELECT car, driver FROM drivers WHERE session_id=?", (sid,))}
        risk = sc_stats([db, prior_db]).get(canon(event))
        advisor = TeamAdvisor(view, n_laps, tcars, prior_deg, pit_loss,
                              profiles=car_prof, sc_risk=risk)
    gap_errs, sc_online = [], set()
    advice_log = {}          # lap -> (lo, hi) recommendation active that lap
    sc_alerts = []
    undercut_preds = []      # (stopper, rival, predicted_ahead, lap)

    # base pace estimate after 3 green laps (like live)
    base = None
    for _ in range(n_laps):
        view.advance()
        N = view.n
        sc_online |= view.slow_so_far()   # retrospective — see slow_so_far()

        # gap board vs official gap column
        times = {}
        for car in view.cars():
            t, done = view.cum_time(car)
            if done == N:
                times[car] = t
        if times:
            t0 = min(times.values())
            for car, t in times.items():
                off = laps[car][N]["gap_s"]
                if off is not None:
                    gap_errs.append(abs((t - t0) - off))

        if base is None and N >= 4:
            greens = [r["t"] - FUEL_PRIOR * lap - 0.10 * lap
                      for c in view.cars()
                      for lap, r in view.car_laps(c).items()
                      if 2 <= lap <= N and not r["pit"] and lap not in sc_online]
            if len(greens) >= 10:
                base = statistics.median(greens)

        if base is not None and N < n_laps - 2:
            w = advise_window(view, n_laps, pit_loss, base, prior_deg)
            if w:
                advice_log[N] = w

        if advisor is not None:
            team_flags.extend(advisor.evaluate(N in sc_online, base))

        # SC cheap-stop alert: SC on, mandatory window open, car not stopped
        if N in sc_online and N >= EARLIEST_STOP_LAP:
            for car in view.cars():
                if not view.stops_done(car):
                    sc_alerts.append((N, car))

        # undercut predictions at actual stops
        for car in view.cars():
            if stops.get(car) and stops[car][0] == N:   # stopping right now
                t_b, done_b = view.cum_time(car, N - 1)
                if done_b != N - 1:
                    continue
                for rival in view.cars():
                    if rival == car or view.stops_done(rival):
                        continue
                    t_a, done_a = view.cum_time(rival, N - 1)
                    if done_a != N - 1:
                        continue
                    gap = t_b - t_a
                    if 0 < gap <= UNDERCUT_RANGE_S:
                        deg = view.deg_estimate()
                        d1v = deg.get(1)
                        d1 = d1v[0] if d1v and d1v[1] >= MIN_DEG_SUPPORT else prior_deg[0]
                        # per overlap lap the stopper's tyres are ~N laps fresher
                        # -> pace delta ~ deg * N; rival's actual later stop sets
                        # the overlap (live tool would assume 2-3 laps of cover)
                        rival_stop = next((l for l in stops.get(rival, [])
                                           if l >= N), None)
                        overlap = (rival_stop - N) if rival_stop else 2
                        swing = max(0, overlap) * d1 * N
                        undercut_preds.append(
                            {"stopper": car, "rival": rival, "lap": N,
                             "rival_stop": rival_stop, "predicted": swing > gap})

    # ---------------- scoring ---------------- #
    final_pos = {car: cl[max(cl)]["pos"] for car, cl in laps.items()
                 if max(cl) == n_laps}
    winner = min(final_pos, key=final_pos.get) if final_pos else None
    win_stop = stops.get(winner, [None])[0] if winner else None
    # was the winner's stop inside the advice window active on their in-lap-1?
    advice_at = advice_log.get((win_stop or 2) - 1)
    winner_in_window = (advice_at and win_stop and
                        advice_at[0] - 2 <= win_stop <= advice_at[1] + 2)
    winner_under_sc = bool(win_stop and (win_stop in sc_offline
                                         or win_stop + 1 in sc_offline))
    winner_rush = bool(win_stop and win_stop <= MIN_LAPS_BEFORE_STOP + 3)

    # undercut hit rate vs the LOCAL outcome: order once both cars have
    # completed their stops (+2 laps), not the end-of-race positions
    def cum_at(car, upto):
        cl = [r["t"] for lap, r in laps.get(car, {}).items() if lap <= upto]
        return (sum(cl), len(cl))

    hits = tries = 0
    for p in undercut_preds:
        s, r = p["stopper"], p["rival"]
        if not p["rival_stop"]:
            continue
        check_lap = min(p["rival_stop"] + 2, n_laps)
        ts, ns = cum_at(s, check_lap)
        tr, nr = cum_at(r, check_lap)
        if ns != check_lap or nr != check_lap:
            continue  # someone retired / lapped — outcome not comparable
        actually_ahead = ts < tr
        tries += 1
        hits += (p["predicted"] == actually_ahead)

    res = {
        "event": event, "laps": n_laps,
        "gap_err_mean": round(statistics.mean(gap_errs), 3) if gap_errs else None,
        "gap_err_max": round(max(gap_errs), 3) if gap_errs else None,
        "gap_checks": len(gap_errs),
        "sc_online": sorted(sc_online), "sc_offline": sorted(sc_offline),
        "winner": winner, "winner_stop": win_stop,
        "advice_at_stop": advice_at,
        "winner_verdict": ("SC-stop" if winner_under_sc else
                           "in-window" if winner_in_window else
                           "undercut-rush" if winner_rush else "outside"),
        "prior_deg": prior_deg, "pit_loss_used": pit_loss,
        "sc_alert_cars": len({c for _, c in sc_alerts}),
        "undercut_preds": tries, "undercut_hits": hits,
    }
    if not quiet:
        print(f"\n== {event} feature ({n_laps} laps) ==")
        print(f" gap board vs official: mean {res['gap_err_mean']}s, "
              f"max {res['gap_err_max']}s over {res['gap_checks']} car-laps")
        print(f" SC online {res['sc_online']} vs offline {res['sc_offline']}")
        print(f" winner car {winner} stopped lap {win_stop}; advice window at the "
              f"time {advice_at} -> {res['winner_verdict']}")
        if sc_alerts:
            print(f" SC cheap-stop alerts fired for {res['sc_alert_cars']} cars")
        if tries:
            print(f" undercut predictions: {hits}/{tries} correct")
        if team_flags:
            names = {c: d for c, d in con.execute(
                "SELECT car, driver FROM drivers WHERE session_id=?", (sid,))}
            print(f"\n --- {team.upper()} pit-wall feed "
                  f"(cars {', '.join('#'+str(c) for c in tcars)}) ---")
            for f in team_flags:
                mark = "!" if f["urgent"] else " "
                who = names.get(f["car"], f"#{f['car']}").split()[-1]
                print(f" {mark} L{f['lap']:>2d} {who:<14.14s} "
                      f"{f['type']:<15s} {f['msg']}")
            actual = {c: stops.get(c, [None])[0] for c in tcars}
            print(f"   (actual stops: " + ", ".join(
                f"{names.get(c,'#'+str(c)).split()[-1]} lap {l}"
                for c, l in actual.items()) + ")")
    res["team_flags"] = team_flags
    con.close()
    return res


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat replay")
    p.add_argument("--db", type=Path, default=Path("data/f2.sqlite"))
    p.add_argument("--prior-db", type=Path, default=None,
                   help="last season's DB for pre-race deg/pit-loss priors")
    p.add_argument("--event", action="append",
                   help="event slug (repeatable); default: all in DB")
    p.add_argument("--team", help="team name pattern (e.g. campos) — print the "
                   "pit-wall advisory feed for that team's cars")
    args = p.parse_args(argv)
    con = sqlite3.connect(args.db)
    events = args.event or [e for (e,) in con.execute(
        "SELECT event FROM sessions WHERE session_code='r2' ORDER BY round")]
    con.close()
    for ev in events:
        try:
            replay(args.db, ev, prior_db=args.prior_db, team=args.team)
        except Exception as exc:  # noqa: BLE001 — smoke test must report, not die
            print(f"\n== {ev}: REPLAY FAILED: {exc!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
