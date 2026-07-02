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
                 prior_deg: tuple[float, float], pit_loss: float,
                 profiles: dict[int, dict] | None = None,
                 sc_risk: dict | None = None):
        self.view = view
        self.n_laps = n_laps
        self.team = team_cars
        self.prior = prior_deg
        self.pit_loss = pit_loss
        # car -> season profile from f2strat.rivals (uc_win_pct, crew_delta,
        # inlap/outlap, st_delta, start_avg ...); rival-specific weighting
        self.prof = profiles or {}
        # this track's historical SC likelihood (f2strat.models.scrisk):
        # {p_race, hazard_per_lap, phases, races}
        self.sc_risk = sc_risk or {}
        self._fired: set[tuple] = set()   # (car, type[, rival]) edge memory
        self._sc_phase = 0                # increments on each new SC phase
        self._sc_prev = False

    def _sc_option(self, until_lap: int) -> tuple[float, float] | None:
        """(P(new SC before until_lap), expected saving s) from the track hazard."""
        import math
        hz = self.sc_risk.get("hazard_per_lap")
        if not hz or until_lap <= self.view.n:
            return None
        p = 1 - math.exp(-hz * (until_lap - self.view.n))
        return p, 0.26 * self.pit_loss

    # ---------------- rival-profile helpers ---------------- #

    def _pit_phase(self, car: int) -> float | None:
        """Personal pit-phase cost (in-lap + out-lap + crew), s. Lower = better."""
        p = self.prof.get(car) or {}
        if p.get("inlap") is None or p.get("outlap") is None:
            return None
        return p["inlap"] + p["outlap"] + (p.get("crew_delta") or 0.0)

    def _pit_edge(self, me: int, rival: int) -> float:
        """Positive = RIVAL executes the pit phase better than us (s, capped)."""
        a, b = self._pit_phase(rival), self._pit_phase(me)
        if a is None or b is None:
            return 0.0
        return max(-2.0, min(2.0, b - a))

    def _uc_pct(self, car: int):
        return (self.prof.get(car) or {}).get("uc_win_pct")

    def _passability(self, me: int, rival: int) -> str:
        """How hard is this rival to pass on track (speed-trap profile)."""
        st_r = (self.prof.get(rival) or {}).get("st_delta")
        st_m = (self.prof.get(me) or {}).get("st_delta")
        if st_r is None or st_m is None:
            return ""
        d = st_r - st_m
        if d >= 3:
            return f" — DRS-proof (+{d:.0f} km/h on us through the traps)"
        if d <= -3:
            return f" — passable on track ({d:.0f} km/h down on the straights)"
        return ""

    def _trait(self, car: int) -> str:
        p = self.prof.get(car) or {}
        bits = []
        if p.get("uc_win_pct") is not None and p.get("uc_att", 0) >= 3:
            bits.append(f"UC {p['uc_win_pct']}%")
        if p.get("crew_delta") is not None:
            bits.append(f"crew {p['crew_delta']:+.1f}s")
        if p.get("st_delta") is not None:
            bits.append(f"traps {p['st_delta']:+.1f}")
        if p.get("start_avg") is not None:
            bits.append(f"starts {p['start_avg']:+.1f}")
        return ", ".join(bits)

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
                         + (" (clear air)" if d >= CLEAR_AIR else " (TRAFFIC)")
                         + self._passability(car, c))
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
        if sc_active and not self._sc_prev:
            self._sc_phase += 1
        self._sc_prev = sc_active
        flags = []
        gaps = self._gaps_now()

        for car in self.team:
            cl = self.view.car_laps(car)
            if not cl:
                continue
            if max(cl) < N - 1:
                # crashed / stopped on track: suspend all advice (once)
                if not self._stopped(car) and self._once((car, "RETIRED")):
                    flags.append({"lap": N, "car": car, "type": "RETIRED",
                                  "msg": "no longer running — advice suspended",
                                  "urgent": False})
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

            # pre-race style briefing once gaps exist: who's around us and how
            # they behave (starts / undercut record / crew / straightline)
            if N == 2 and car in gaps:
                order = sorted(gaps, key=gaps.get)
                idx = order.index(car)
                near = [c for c in order[max(0, idx - 2):idx + 3] if c != car]
                lines = [f"#{c} {self._trait(c)}".strip() for c in near
                         if self._trait(c)]
                if lines:
                    emit("BRIEFING", "around us: " + " | ".join(lines),
                         once_key=())

            # window lifecycle (F2 feature = ONE mandatory stop; the optimizer
            # and this advisor only ever plan a single stop)
            if not stopped and N == EARLIEST_STOP_LAP:
                w = f", free-track optimum laps {window[0]}–{window[1]}" if window else ""
                sc_note = ""
                if self.sc_risk.get("races"):
                    sc_note = (f"; hist SC here: {self.sc_risk['phases']} phases in "
                               f"{self.sc_risk['races']} races = "
                               f"{self.sc_risk['p_race']:.0%} chance this race")
                emit("WINDOW_OPEN",
                     f"one-stop race: mandatory-stop window OPEN{w}{sc_note}",
                     once_key=())
            if not stopped and window and window[0] <= N + 1 <= window[1]:
                opt = self._sc_option(window[1])
                sc_note = ""
                if opt and opt[0] >= 0.25:
                    p, save = opt
                    sc_note = (f" SC option: ~{p:.0%} chance of an SC before "
                               f"lap {window[1]} (cheap stop saves ~{save:.0f}s, "
                               f"EV ~{p * save:.0f}s) — bias to the LATE edge "
                               f"and react.")
                emit("OPTIMUM", f"inside the free-track window "
                     f"(laps {window[0]}–{window[1]}) — box when traffic allows; "
                     + self._rejoin(car, gaps) + sc_note, once_key=())
            if not stopped and self.n_laps - 6 <= N < self.n_laps - 1:
                left = self.n_laps - 1 - N   # legal in-laps remaining (N+1..n-1)
                emit("WINDOW_CLOSING",
                     ("LAST chance — box NEXT lap or take the +30s penalty"
                      if left == 1 else
                      f"only {left} legal laps left for the mandatory stop — box NOW"),
                     urgent=True, once_key=(N,))

            # SC cheap stop — once per SC PHASE, and never on the last lap
            # (a stop on the final lap is not permitted, Art. 38.9)
            if sc_active and not stopped and \
                    EARLIEST_STOP_LAP <= N < self.n_laps - 1:
                saving = 0.26 * self.pit_loss
                emit("SC_STOP",
                     f"SC/slow track & stop pending — BOX NOW, saves ~{saving:.0f}s "
                     f"vs green stop (confirm FULL SC: a VSC stop does not count); "
                     + self._rejoin(car, gaps), urgent=True,
                     once_key=(self._sc_phase,))

            # undercut threats / opportunities vs unstopped same-lap rivals
            g_me = gaps.get(car)
            if g_me is None or stopped or N < EARLIEST_STOP_LAP:
                continue
            my_age = self._age(car)
            for rival, g_r in gaps.items():
                if rival == car or rival in self.team or self._stopped(rival):
                    continue
                gap = g_r - g_me
                edge = self._pit_edge(car, rival)   # >0 = rival better in pit phase
                if 0 < gap <= self._swing(my_age) + edge + THREAT_MARGIN:
                    uc = self._uc_pct(rival)
                    threat_hot = (uc or 0) >= 40 or edge > 0.5
                    detail = []
                    if uc is not None:
                        detail.append(f"converts {uc}% of undercuts")
                    if abs(edge) >= 0.3:
                        detail.append(f"pit-phase {edge:+.1f}s vs us")
                    d = f" ({'; '.join(detail)})" if detail else ""
                    emit("UNDERCUT_THREAT",
                         f"#{rival} is {gap:.1f}s behind and can undercut "
                         f"(~{self._swing(my_age) + max(0, edge):.1f}s swing over "
                         f"{UNDERCUT_OVERLAP} laps){d} — "
                         f"{'cover or box FIRST' if threat_hot else 'monitor; cover if they box'}; "
                         + self._rejoin(car, gaps),
                         urgent=threat_hot, once_key=(rival,))
                elif 0 < -gap <= self._swing(self._age(rival)) - edge:
                    swing_eff = self._swing(self._age(rival)) - edge
                    emit("UNDERCUT_OPP",
                         f"undercut available on #{rival} {-gap:.1f}s ahead "
                         f"(~{swing_eff:.1f}s effective swing incl. our pit-phase "
                         f"edge {-edge:+.1f}s){self._passability(car, rival)} — box now; "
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
