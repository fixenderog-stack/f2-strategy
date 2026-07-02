"""Team pit-wall advisor: best-stop recommendation + flagged opportunities.

Evaluated fresh every lap from a LiveView (data up to the current lap only —
works identically over the replay harness and, later, the live feed):

  WINDOW_OPEN      mandatory-stop window entered; current optimum + window
  OPTIMUM          this lap is inside 1 lap of the free-track optimum -> box soon
  WINDOW_CLOSING   unstopped and running out of legal laps -> must box
  SC_STOP          SC/slow track while our stop is pending -> cheap stop, box now
                   (caveat carried in the message: a VSC stop does NOT count
                   as the mandatory stop — live feed distinguishes SC vs VSC)
  UNDERCUT_THREAT  unstopped rival close behind can undercut us -> cover
  UNDERCUT_OPP     unstopped rival close ahead is undercuttable -> box now
  RIVAL_PITTED     direct rival just pitted -> react/overcut decision
  REJOIN           traffic forecast attached to any box-now class flag

Flags are edge-triggered (emitted when they become true) except SC_STOP,
which repeats while the situation holds. All numbers quantified from the
same deg/pit-loss model the optimizer uses.
"""

from __future__ import annotations

import statistics

from f2strat.models.fit import FUEL_PRIOR
from f2strat.sim.race import EARLIEST_STOP_LAP, OUTLAP_PENALTY
from f2strat.sim.replay import LiveView, MIN_DEG_SUPPORT, advise_window

UNDERCUT_OVERLAP = 2      # planning assumption: rival covers within ~2 laps
THREAT_MARGIN = 1.0       # s — flag threats before they are fully "in range"
RIVAL_RANGE = 5.0         # s — who counts as a direct rival for RIVAL_PITTED
CLEAR_AIR = 2.5           # s — rejoin gap that counts as free air


class TeamAdvisor:
    def __init__(self, view: LiveView, n_laps: int, team_cars: list[int],
                 prior_deg: tuple[float, float], pit_loss: float):
        self.view = view
        self.n_laps = n_laps
        self.team = team_cars
        self.prior = prior_deg
        self.pit_loss = pit_loss
        self._fired: set[tuple] = set()   # (car, type[, rival]) edge memory

    # ---------------- model helpers ---------------- #

    def _deg(self, stint: int) -> float:
        est = self.view.deg_estimate().get(stint)
        return est[0] if est and est[1] >= MIN_DEG_SUPPORT else \
            self.prior[min(stint, 2) - 1]

    def _age(self, car: int) -> int:
        stops = self.view.stops_done(car)
        return self.view.n - (stops[-1] if stops else 0)

    def _stopped(self, car: int) -> bool:
        return bool(self.view.stops_done(car))

    def _gaps_now(self) -> dict[int, float]:
        """gap to leader for cars on the lead lap at lap N."""
        out = {}
        times = {}
        for car in self.view.cars():
            t, done = self.view.cum_time(car)
            if done == self.view.n:
                times[car] = t
        if not times:
            return out
        t0 = min(times.values())
        return {car: t - t0 for car, t in times.items()}

    def _swing(self, old_car_age: int) -> float:
        """predicted gain of a fresh-tyre car vs old_car over the overlap."""
        return UNDERCUT_OVERLAP * self._deg(1) * max(0, old_car_age)

    def _rejoin(self, car: int, gaps: dict[int, float]) -> str:
        g_after = gaps.get(car)
        if g_after is None:
            return ""
        g_after += self.pit_loss
        ahead = [(g_after - g, c) for c, g in gaps.items()
                 if c != car and g < g_after]
        behind = [(g - g_after, c) for c, g in gaps.items()
                  if c != car and g >= g_after]
        parts = []
        if ahead:
            d, c = min(ahead)
            parts.append(f"rejoin {d:.1f}s behind #{c}"
                         + (" (clear air)" if d >= CLEAR_AIR else " (TRAFFIC)"))
        else:
            parts.append("rejoin in the lead")
        if behind:
            d, c = min(behind)
            parts.append(f"{d:.1f}s ahead of #{c}")
        return "; ".join(parts)

    def _once(self, key: tuple) -> bool:
        if key in self._fired:
            return False
        self._fired.add(key)
        return True

    # ---------------- the per-lap evaluation ---------------- #

    def evaluate(self, sc_active: bool, base: float | None) -> list[dict]:
        N = self.view.n
        flags = []
        gaps = self._gaps_now()

        for car in self.team:
            if car not in self.view.cars():
                continue
            stopped = self._stopped(car)
            window = None
            if not stopped and base is not None and N < self.n_laps - 2:
                window = advise_window(self.view, self.n_laps, self.pit_loss,
                                       base, self.prior)

            def emit(type_, msg, urgent=False, once_key=None):
                if once_key is None or self._once((car, type_) + tuple(once_key)):
                    flags.append({"lap": N, "car": car, "type": type_,
                                  "msg": msg, "urgent": urgent})

            # window lifecycle
            if not stopped and N == EARLIEST_STOP_LAP:
                w = f", free-track optimum laps {window[0]}–{window[1]}" if window else ""
                emit("WINDOW_OPEN", f"mandatory-stop window OPEN{w}",
                     once_key=())
            if not stopped and window and window[0] <= N + 1 <= window[1]:
                emit("OPTIMUM", f"inside the free-track window "
                     f"(laps {window[0]}–{window[1]}) — box when traffic allows; "
                     + self._rejoin(car, gaps), once_key=())
            if not stopped and N >= self.n_laps - 6:
                emit("WINDOW_CLOSING",
                     f"only {self.n_laps - 1 - N} legal laps left for the "
                     f"mandatory stop — box NOW", urgent=True, once_key=(N,))

            # SC cheap stop (repeats while it holds)
            if sc_active and not stopped and N >= EARLIEST_STOP_LAP:
                saving = 0.26 * self.pit_loss
                emit("SC_STOP",
                     f"SC/slow track & stop pending — BOX NOW, saves ~{saving:.0f}s "
                     f"vs green stop (confirm FULL SC: a VSC stop does not count); "
                     + self._rejoin(car, gaps), urgent=True)

            # undercut threats / opportunities vs unstopped same-lap rivals
            g_me = gaps.get(car)
            if g_me is None or stopped or N < EARLIEST_STOP_LAP:
                continue
            my_age = self._age(car)
            for rival, g_r in gaps.items():
                if rival == car or rival in self.team or self._stopped(rival):
                    continue
                gap = g_r - g_me
                if 0 < gap <= self._swing(my_age) + THREAT_MARGIN:
                    emit("UNDERCUT_THREAT",
                         f"#{rival} is {gap:.1f}s behind and can undercut "
                         f"(~{self._swing(my_age):.1f}s swing over {UNDERCUT_OVERLAP} laps) "
                         f"— cover or box first; " + self._rejoin(car, gaps),
                         urgent=True, once_key=(rival,))
                elif 0 < -gap <= self._swing(self._age(rival)):
                    emit("UNDERCUT_OPP",
                         f"undercut available on #{rival} {-gap:.1f}s ahead "
                         f"(~{self._swing(self._age(rival)):.1f}s swing) — box now; "
                         + self._rejoin(car, gaps), once_key=(rival,))

            # direct rival pitted this lap
            for rival, g_r in gaps.items():
                if rival == car or rival in self.team:
                    continue
                if abs(g_r - g_me) <= RIVAL_RANGE and \
                        self.view.car_laps(rival).get(N, {}).get("pit"):
                    emit("RIVAL_PITTED",
                         f"#{rival} ({abs(g_r - g_me):.1f}s "
                         f"{'ahead' if g_r < g_me else 'behind'}) pitted — "
                         f"{'they attempt the undercut: box next lap to cover or commit to overcut' if g_r > g_me else 'stay out = overcut attempt on old tyres'}",
                         once_key=(rival, N))
        return flags
