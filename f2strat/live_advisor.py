"""Minimal LIVE pit-wall advisor (first flight: Silverstone feature 2026-07-05).

Tails the newest F2 recording file AS THE RECORDER WRITES IT, merges the
datafeed deltas into car state, detects lap completions (laps.Value increments
-> last.Value = that lap's time) and pit stops (pits.Value increments), builds
the same laps/stops structures the replay harness uses, and runs the SAME
TeamAdvisor after every new leader lap. Calls append to site/live-silverstone
.html (deployed every DEPLOY_EVERY laps so the phone page updates during the
race). Also usable offline: --replay <recording.jsonl> runs the identical code
over a finished file (the validation used before arming).
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from f2strat.models.scrisk import canon, sc_stats
from f2strat.sim.race import EARLIEST_STOP_LAP
from f2strat.sim.replay import LiveView, _track_priors
from f2strat.strategy import TeamAdvisor

EVENT, N_LAPS, TEAM = "silverstone", 29, "campos"
DEPLOY_EVERY = 3


def t2s(v: str) -> float | None:
    m = re.match(r"^(?:(\d+):)?(\d\d?\.\d+)$", v or "")
    return int(m.group(1) or 0) * 60 + float(m.group(2)) if m else None


def merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = v


class LiveLoop:
    def __init__(self, tcars, profiles, prior_deg, pit_loss, risk):
        self.state: dict[str, dict] = {}
        self.laps: dict[int, dict] = {}
        self.stops: dict[int, list] = {}
        self.done: dict[int, int] = {}
        self.pitn: dict[int, int] = {}
        self.view = LiveView(self.laps, self.stops)
        self.adv = TeamAdvisor(self.view, N_LAPS, tcars, prior_deg, pit_loss,
                               profiles=profiles, sc_risk=risk)
        self.leader_lap = 0
        self.log: list[str] = []
        self.sc = False

    def feed(self, frame: dict):
        for m in frame.get("M", []):
            a = m.get("A") or []
            if m.get("M") == "trackfeed" and len(a) > 1 and isinstance(a[1], dict):
                self.sc = str(a[1].get("Value")) in ("4", "5", "6", "7")
            if m.get("M") != "datafeed" or len(a) < 3 or not isinstance(a[2], dict):
                continue
            for upd in a[2].get("lines") or []:
                num = (upd.get("driver") or {}).get("RacingNumber")
                if not num:
                    continue
                merge(self.state.setdefault(num, {}), upd)
                self._lap_check(int(num))
        self._advance()

    def _lap_check(self, car: int):
        d = self.state[str(car)]
        # STOP detection: the official pits.Value counter increments on EVERY
        # pit-lane entry (pre-race recon runs, red-flag regroupings) -> use the
        # status.InPit 0->1 transition, and register it as the mandatory stop
        # ONLY once the window is open (Art. 38.9: stops before 6 laps
        # completed do not count anyway)
        inpit = (d.get("status") or {}).get("InPit")
        was = self.pitn.get(car, 0)
        if inpit == 1 and was != 1:
            laps_now = self.done.get(car, 0)
            if laps_now >= EARLIEST_STOP_LAP:
                self.stops.setdefault(car, []).append(laps_now)
                self.laps.setdefault(car, {}).setdefault(
                    laps_now, {"t": 120.0, "pit": 1, "pos": None,
                               "gap_s": None, "gap_text": None})["pit"] = 1
        if inpit is not None:
            self.pitn[car] = inpit
        try:
            laps_done = int((d.get("laps") or {}).get("Value") or 0)
        except ValueError:
            return
        prev = self.done.get(car, 0)
        if laps_done > prev:
            t = t2s(((d.get("last") or {}).get("Value")) or "")
            pos = (d.get("position") or {}).get("Value")
            self.laps.setdefault(car, {}).setdefault(laps_done, {
                "t": t or 120.0, "pit": 0,
                "pos": int(pos) if pos else None, "gap_s": None, "gap_text": None})
            self.done[car] = laps_done

    def _advance(self):
        lead = max(self.done.values(), default=0)
        while self.leader_lap < lead:
            self.leader_lap += 1
            self.view.n = self.leader_lap
            base = None
            greens = [r["t"] for cl in self.laps.values() for lp, r in cl.items()
                      if 2 <= lp <= self.leader_lap and not r["pit"]]
            if len(greens) >= 10:
                import statistics
                base = statistics.median(greens)
            for f in self.adv.evaluate(self.sc, base):
                line = (f"L{f['lap']:>2} {'!' if f['urgent'] else ' '} "
                        f"#{f['car']} {f['type']}: {f['msg']}")
                self.log.append(line)
                print(line.encode("ascii", "replace").decode(), flush=True)

    def page(self) -> str:
        body = "\n".join(reversed(self.log)) or "waiting for green flag..."
        return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<meta http-equiv='refresh' content='60'>"
                "<meta name='robots' content='noindex'><title>LIVE pit wall</title>"
                "</head><body style='background:#0d0d0d;color:#c3c2b7;"
                "font:13px/1.7 system-ui;padding:16px'>"
                f"<b style='color:#fff'>CAMPOS LIVE PIT WALL — leader lap "
                f"{self.leader_lap}/{N_LAPS}{' — SC' if self.sc else ''}</b><br><br>"
                f"<pre style='overflow-x:auto;white-space:pre-wrap'>{body}"
                "</pre></body></html>")


def main(argv=None) -> int:
    import argparse
    import glob
    p = argparse.ArgumentParser(prog="f2strat live")
    p.add_argument("--replay", type=Path, help="run over a finished recording")
    p.add_argument("--minutes", type=int, default=120, help="live mode duration")
    args = p.parse_args(argv)

    from f2strat.rivals import profile_season
    from f2strat.sim.replay import team_cars
    import sqlite3
    db = Path("data/f2_2026.sqlite")
    prof_by_name = profile_season(db)
    con = sqlite3.connect(db)
    last = con.execute("SELECT id FROM sessions WHERE session_code='r2' "
                       "ORDER BY round DESC LIMIT 1").fetchone()[0]
    names = dict(con.execute(
        "SELECT car, driver FROM drivers WHERE session_id=?", (last,)))
    con.close()
    profiles = {c: prof_by_name.get(d, {}) for c, d in names.items()}
    tcars = [c for c, d in names.items()
             if "ampos" in (prof_by_name.get(d, {}).get("team") or "")]
    prior_deg, pit_loss = _track_priors(EVENT, Path("data/f2.sqlite"))
    risk = sc_stats([db, Path("data/f2.sqlite")]).get(canon(EVENT))
    loop = LiveLoop(tcars or [6, 5], profiles, prior_deg, pit_loss, risk)
    print(f"[live] team cars {tcars or [6, 5]}, priors {prior_deg}, "
          f"pit {pit_loss}, SC p={risk['p_race'] if risk else '?'}")

    def push(fh):
        fh.write(loop.page())

    if args.replay:
        for l in open(args.replay, encoding="utf-8"):
            try:
                fr = json.loads(json.loads(l)["payload"])
            except Exception:
                continue
            if isinstance(fr, dict):
                loop.feed(fr)
        print(f"[live-replay] leader laps {loop.leader_lap}, "
              f"calls {len(loop.log)}")
        return 0

    # LIVE: tail the newest F2 recording as the recorder appends to it
    deadline = time.time() + args.minutes * 60
    last_deploy_lap = 0
    fpath = None
    fh = None
    while time.time() < deadline:
        newest = sorted(glob.glob("data/recordings/F2_*.jsonl"))[-1]
        if newest != fpath:
            fpath, fh = newest, open(newest, encoding="utf-8")
            print(f"[live] tailing {fpath}")
        line = fh.readline()
        if not line:
            time.sleep(1.0)
            continue
        try:
            fr = json.loads(json.loads(line)["payload"])
        except Exception:
            continue
        if isinstance(fr, dict):
            loop.feed(fr)
        if loop.leader_lap >= last_deploy_lap + DEPLOY_EVERY:
            last_deploy_lap = loop.leader_lap
            Path("site/live-silverstone.html").write_text(loop.page(),
                                                          encoding="utf-8")
            arch = Path("logs/live_pages")
            arch.mkdir(exist_ok=True)
            (arch / f"lap_{loop.leader_lap:03d}.html").write_text(
                loop.page(), encoding="utf-8")
            subprocess.Popen("vercel deploy --prod --yes", shell=True,
                             cwd="site", stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    Path("site/live-silverstone.html").write_text(loop.page(), encoding="utf-8")
    subprocess.run("vercel deploy --prod --yes", shell=True, cwd="site",
                   capture_output=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
