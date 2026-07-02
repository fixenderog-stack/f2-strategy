"""Competitor analysis: profile every rival on the grid from the lap DB.

Per driver, aggregated over a season's feature races (medians across races,
clean green laps only — SC/red/in/out/lap-1 excluded):

  pace_delta   s/lap vs the field's clean median (negative = faster than field)
  deg          s/lap tyre-deg slope (from the per-stint joint fits)
  consistency  median abs deviation of clean laps around own median (s)
  stop_lap     median first GREEN-flag stop lap (window opens lap 6):
               ~6-8 = window rusher, higher = runs long
  sc_stop_pct  share of first stops taken under/adjacent to SC (opportunism)
  uc_att       undercut attempts: green first-stops with an unstopped rival
               <3s ahead;  uc_win = share where they emerged ahead
  crew_delta   team pit-lane transit median vs event median (s, negative = fast crew)
  inlap/outlap own in-lap / out-lap excess vs own clean pace (s) — undercut craft

CLI prints the table; `render_rivals_html` builds the shareable dashboard page
(pace-vs-deg strategic map + sortable table, Campos highlighted).
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

from f2strat.models.fit import FUEL_PRIOR, fit_race, load_session, slow_laps

UNDERCUT_RANGE_S = 3.0
TEAM_PATTERN = "ampos"   # Campos Racing (matching drivers.team)


def _clean_laps(car_laps: dict, sc: set, out_laps: set) -> list[float]:
    return [r["t"] for lap, r in car_laps.items()
            if not r["pit"] and lap != 1 and lap not in sc and lap not in out_laps]


def _slope(pts: list[tuple[int, float]]) -> float | None:
    """OLS slope of (age, value); None if degenerate."""
    if len(pts) < 5:
        return None
    xs = [a for a, _ in pts]
    ys = [v for _, v in pts]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def profile_season(db: Path) -> dict:
    con = sqlite3.connect(db)
    events = [e for (e,) in con.execute(
        "SELECT event FROM sessions WHERE session_code='r2' ORDER BY round")]
    acc: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    meta: dict[str, dict] = {}
    track_detail: dict[str, dict] = defaultdict(dict)   # driver -> event -> metrics

    for event in events:
        try:
            sid, laps, stops = load_session(con, event, "r2")
        except KeyError:
            continue
        sc = slow_laps(laps)
        sectors: dict[int, dict[int, tuple]] = defaultdict(dict)
        for car, lap, s1, s2, s3, v1, v2, v3 in con.execute(
                "SELECT car, lap, s1, s2, s3, v1, v2, v3 FROM sectors "
                "WHERE session_id=?", (sid,)):
            sectors[car][lap] = (s1, s2, s3, v1, v2, v3)
        traps: dict[int, dict[str, float]] = defaultdict(dict)
        for car, trap, kmh in con.execute(
                "SELECT car, trap, kmh FROM speeds WHERE session_id=?", (sid,)):
            traps[car][trap] = kmh
        st_field = [v["ST"] for v in traps.values() if "ST" in v]
        st_med = statistics.median(st_field) if len(st_field) >= 10 else None
        grid_rows = {car: (gp, qb) for car, gp, qb in con.execute(
            "SELECT car, grid_pos, quali_best_s FROM grid WHERE session_id=?",
            (sid,))}
        q_best = min((qb for _, qb in grid_rows.values() if qb), default=None)
        n_laps = max(max(cl) for cl in laps.values())
        drivers = {car: (drv, team) for car, drv, team in con.execute(
            "SELECT car, driver, team FROM drivers WHERE session_id=?", (sid,))}

        # cumulative times for undercut outcome checks
        def cum(car, upto):
            cl = [r["t"] for lap, r in laps.get(car, {}).items() if lap <= upto]
            return (sum(cl), len(cl))

        # field clean median
        all_clean = []
        per_car_clean: dict[int, list[float]] = {}
        clean_lapset: dict[int, set[int]] = {}
        for car, cl in laps.items():
            outs = {s + 1 for s in stops.get(car, [])}
            v = _clean_laps(cl, sc, outs)
            per_car_clean[car] = v
            clean_lapset[car] = {lap for lap, r in cl.items()
                                 if not r["pit"] and lap != 1
                                 and lap not in sc and lap not in outs}
            all_clean += v
        if len(all_clean) < 50:
            continue
        field_med = statistics.median(all_clean)

        # field sector/speed medians over clean laps (indexes 0-2 times, 3-5 speeds)
        field_sec: list[list[float]] = [[], [], [], [], [], []]
        car_sec: dict[int, list[list[float]]] = {}
        for car, secs in sectors.items():
            mine: list[list[float]] = [[], [], [], [], [], []]
            for lap in clean_lapset.get(car, ()):
                row = secs.get(lap)
                if not row:
                    continue
                for i, v in enumerate(row):
                    if v is not None:
                        mine[i].append(v)
                        field_sec[i].append(v)
            car_sec[car] = mine
        field_sec_med = [statistics.median(v) if len(v) >= 30 else None
                         for v in field_sec]

        # per-stint deg fits for this race
        fit = fit_race(laps, stops, sc)
        deg_by_car: dict[int, list[float]] = defaultdict(list)
        if fit.get("ok"):
            for s in fit["stints"]:
                if abs(s["deg_s_per_lap"]) < 1.0:
                    deg_by_car[s["car"]].append(s["deg_s_per_lap"])

        # team transit medians (crew speed), normalized per event
        durs = defaultdict(list)
        for car, dur in con.execute(
                "SELECT car, duration_s FROM pitstops WHERE session_id=? "
                "AND duration_s IS NOT NULL", (sid,)):
            if car in drivers:
                durs[drivers[car][1]].append(dur)
        ev_durs = [d for v in durs.values() for d in v]
        ev_med = statistics.median(ev_durs) if ev_durs else None

        for car, cl in laps.items():
            if car not in drivers:
                continue
            drv, team = drivers[car]
            meta[drv] = {"team": team}
            clean = per_car_clean[car]
            if len(clean) < 5:
                continue
            own_med = statistics.median(clean)
            acc[drv]["pace"].append(own_med - field_med)
            acc[drv]["mad"].append(statistics.median(
                abs(t - own_med) for t in clean))
            acc[drv]["races"].append(event)

            # --- track-section detail: sector/speed deltas + sector deg ----- #
            mine = car_sec.get(car)
            if mine and all(f is not None for f in field_sec_med):
                d = {}
                for i, key in enumerate(("s1", "s2", "s3", "v1", "v2", "v3")):
                    if len(mine[i]) >= 5:
                        d[key] = round(statistics.median(mine[i])
                                       - field_sec_med[i], 3)
                # sector deg: slope of each sector time vs tyre age, per stint,
                # driver median across stints. The fuel-burn benefit (~FUEL_PRIOR
                # s/lap over the whole lap) is removed first, distributed across
                # sectors by their share of lap time — otherwise every sector's
                # deg is understated by its fuel share.
                slopes: dict[int, list[float]] = defaultdict(list)
                bounds = [0] + (stops.get(car) or [])
                for s_i, start in enumerate(bounds):
                    end = bounds[s_i + 1] if s_i + 1 < len(bounds) else 10 ** 9
                    for sec_i in range(3):
                        fuel_i = FUEL_PRIOR * (field_sec_med[sec_i] / field_med)
                        pts = [(lap - start,
                                sectors[car][lap][sec_i] - fuel_i * lap)
                               for lap in clean_lapset.get(car, ())
                               if start < lap <= end and lap in sectors[car]
                               and sectors[car][lap][sec_i] is not None]
                        sl = _slope(pts)
                        if sl is not None and abs(sl) < 0.5:
                            slopes[sec_i].append(sl)
                for sec_i in range(3):
                    if slopes.get(sec_i):
                        d[f"deg{sec_i + 1}"] = round(
                            statistics.median(slopes[sec_i]), 4)
                        acc[drv][f"secdeg{sec_i + 1}"].append(d[f"deg{sec_i + 1}"])
                if d:
                    track_detail[drv][event] = d
                    for key in ("s1", "s2", "s3", "v1", "v2", "v3"):
                        if key in d:
                            acc[drv]["sd_" + key].append(d[key])

            # --- top speed / tow / start / quali ---------------------------- #
            if st_med is not None and "ST" in traps.get(car, {}):
                acc[drv]["st_delta"].append(traps[car]["ST"] - st_med)
                acc[drv]["st_best"].append(traps[car]["ST"])
            if mine:
                # tow exploitation: peak vs typical trap speed over racing laps
                gains = []
                for i in (3, 4, 5):
                    v = sorted(mine[i])
                    if len(v) >= 8:
                        gains.append(v[int(0.9 * (len(v) - 1))]
                                     - statistics.median(v))
                if gains:
                    acc[drv]["tow"].append(statistics.median(gains))
            g = grid_rows.get(car)
            if g and 1 in cl and cl[1].get("pos"):
                acc[drv]["start"].append(g[0] - cl[1]["pos"])
            if g and g[1] and q_best:
                acc[drv]["quali"].append(g[1] - q_best)
            for d in deg_by_car.get(car, []):
                acc[drv]["deg"].append(d)
            if ev_med is not None and durs.get(team):
                acc[drv]["crew"].append(statistics.median(durs[team]) - ev_med)

            first = (stops.get(car) or [None])[0]
            if not first or first >= n_laps:
                continue
            green = first not in sc and first + 1 not in sc
            acc[drv]["sc_stop"].append(0 if green else 1)
            if green:
                acc[drv]["stop_lap"].append(first)
                t_in = cl.get(first, {}).get("t")
                t_out = cl.get(first + 1, {}).get("t")
                if t_in is not None:
                    acc[drv]["inlap"].append(t_in - own_med)
                if t_out is not None:
                    acc[drv]["outlap"].append(t_out - own_med)
                # undercut attempt? rival <3s ahead, unstopped, both on lead lap
                tb, nb = cum(car, first - 1)
                if nb == first - 1:
                    for rival, rstops in laps.items():
                        if rival == car:
                            continue
                        r_first = (stops.get(rival) or [None])[0]
                        if r_first is not None and r_first < first:
                            continue  # rival already stopped
                        ta, na = cum(rival, first - 1)
                        if na != first - 1 or not (0 < tb - ta <= UNDERCUT_RANGE_S):
                            continue
                        acc[drv]["uc_att"].append(rival)
                        if r_first:
                            chk = min(r_first + 2, n_laps)
                            ts_, ns_ = cum(car, chk)
                            tr_, nr_ = cum(rival, chk)
                            if ns_ == chk and nr_ == chk:
                                acc[drv]["uc_win"].append(1 if ts_ < tr_ else 0)
    con.close()

    profiles = {}
    for drv, a in acc.items():
        if not a["pace"]:
            continue
        p = {
            "team": meta[drv]["team"],
            "races": len(a["races"]),
            "pace_delta": round(statistics.median(a["pace"]), 3),
            "consistency": round(statistics.median(a["mad"]), 3) if a["mad"] else None,
            "deg": round(statistics.median(a["deg"]), 3) if a["deg"] else None,
            "stop_lap": statistics.median(a["stop_lap"]) if a["stop_lap"] else None,
            "sc_stop_pct": round(100 * statistics.mean(a["sc_stop"])) if a["sc_stop"] else None,
            "uc_att": len(a["uc_att"]),
            "uc_win_pct": round(100 * statistics.mean(a["uc_win"])) if a["uc_win"] else None,
            "crew_delta": round(statistics.median(a["crew"]), 2) if a["crew"] else None,
            "inlap": round(statistics.median(a["inlap"]), 2) if a["inlap"] else None,
            "outlap": round(statistics.median(a["outlap"]), 2) if a["outlap"] else None,
            "campos": TEAM_PATTERN.lower() in meta[drv]["team"].lower(),
            "st_delta": round(statistics.median(a["st_delta"]), 1) if a["st_delta"] else None,
            "st_best": round(max(a["st_best"]), 1) if a["st_best"] else None,
            "tow": round(statistics.median(a["tow"]), 1) if a["tow"] else None,
            "start_avg": round(statistics.mean(a["start"]), 1) if a["start"] else None,
            "quali_delta": round(statistics.median(a["quali"]), 3) if a["quali"] else None,
        }
        # season sector medians (deltas vs field + sector deg)
        season = {}
        for key in ("s1", "s2", "s3", "v1", "v2", "v3"):
            if a["sd_" + key]:
                season[key] = round(statistics.median(a["sd_" + key]), 3)
        for i in (1, 2, 3):
            if a[f"secdeg{i}"]:
                season[f"deg{i}"] = round(statistics.median(a[f"secdeg{i}"]), 4)
        p["season_sectors"] = season
        p["tracks"] = track_detail.get(drv, {})
        profiles[drv] = p
    return profiles


# --------------------------------------------------------------------------- #
# dashboard page
# --------------------------------------------------------------------------- #

def render_rivals_html(profiles: dict, year: int, series: str = "F2") -> str:
    data = json.dumps(profiles, separators=(",", ":"))
    return (RIVALS_TEMPLATE.replace("__DATA__", data)
            .replace("__YEAR__", f"{series} {year}".replace("F2 ", "")
                     if series == "F2" else f"{year} ({series})"))


RIVALS_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>F2 __YEAR__ rivals — Campos competitor analysis</title>
<style>
:root{--page:#0d0d0d;--surface:#1a1a19;--ink:#fff;--ink2:#c3c2b7;--muted:#898781;
--grid:#2c2c2a;--axis:#383835;--s1:#3987e5;--warn:#fab219;--ring:rgba(255,255,255,.1)}
*{box-sizing:border-box;margin:0}
body{background:var(--page);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:20px;max-width:1280px;margin:0 auto}
h1{font-size:18px;margin-bottom:2px} .sub{color:var(--muted);font-size:12px;margin-bottom:14px}
a{color:var(--s1)}
.panel{background:var(--surface);border:1px solid var(--ring);border-radius:10px;padding:14px;margin-bottom:14px}
h2{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em;margin-bottom:8px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:12.5px}
th{color:var(--muted);font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;text-align:right;
  padding:4px 7px;border-bottom:1px solid var(--axis);cursor:pointer;white-space:nowrap}
th:first-child,th:nth-child(2){text-align:left}
th:hover{color:var(--ink)}
td{padding:3.5px 7px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}
td:first-child,td:nth-child(2){text-align:left}
tr.campos td{background:rgba(57,135,229,.08)}
tr.campos td:first-child{border-left:3px solid var(--s1)}
.good{color:#0ca30c}.bad{color:#e66767}
svg text{font:11px system-ui,-apple-system,"Segoe UI",sans-serif;fill:var(--muted)}
svg .dl{font-weight:600;font-size:11px}
#tip{position:fixed;pointer-events:none;background:#242423;border:1px solid var(--ring);border-radius:7px;
  padding:6px 9px;font-size:12px;display:none;z-index:9;color:var(--ink2)}
#tip b{color:var(--ink)}
.note{color:var(--muted);font-size:11.5px;margin-top:8px;line-height:1.55}
</style></head><body>
<h1>F2 __YEAR__ — Campos competitor analysis</h1>
<div class="sub">Feature races · clean green laps only · medians across events ·
<a href="index.html">back to replays</a></div>

<div class="panel">
<h2>Strategic map — race pace vs tyre degradation</h2>
<svg id="map" width="100%" height="460" role="img" aria-label="Pace vs degradation scatter"></svg>
<div class="note">Left = faster underlying race pace; down = gentler on tyres.
Bottom-left corner is where championships come from. <span style="color:var(--s1)">●</span> Campos ·
<span style="color:#898781">●</span> rivals — hover any dot.</div>
</div>

<div class="panel">
<h2>Track sections — where each driver gains &amp; loses
<select id="evsel" style="margin-left:10px;background:var(--surface);color:var(--ink);
border:1px solid var(--ring);border-radius:6px;padding:3px 8px;font:inherit;font-size:12px"></select></h2>
<div style="overflow-x:auto"><table id="heat"><thead></thead><tbody></tbody></table></div>
<div class="note"><span style="background:rgba(57,135,229,.45);padding:0 6px;border-radius:3px">blue</span>
= advantage vs field median, <span style="background:rgba(230,103,103,.45);padding:0 6px;border-radius:3px">red</span>
= deficit (values always shown). S1–S3 = sector time delta (s); V1–V3 = sector-end speed-trap
delta (km/h, higher = better); Deg S1–S3 = how fast that sector falls off with tyre age (s/lap —
shows WHERE the deg bites: braking/traction sectors go first when the rear goes).
Season = median across events; sample sizes are small early season.</div>
</div>

<div class="panel">
<h2>Grid profile — click a column header to sort</h2>
<table id="grid"><thead><tr>
<th data-k="__name">Driver</th><th data-k="team">Team</th><th data-k="races">R</th>
<th data-k="pace_delta" title="median clean pace vs field, s/lap">Pace &Delta;</th>
<th data-k="quali_delta" title="qualifying best vs pole, s (median across events)">Quali &Delta;</th>
<th data-k="deg" title="tyre deg slope, s/lap">Deg</th>
<th data-k="st_delta" title="speed-trap max vs field median, km/h (median across events)">Top spd &Delta;</th>
<th data-k="st_best" title="best speed-trap figure of the season, km/h">Best ST</th>
<th data-k="tow" title="p90 minus median trap speed over racing laps, km/h — how much they run in tows">Tow</th>
<th data-k="start_avg" title="grid position minus lap-1 position, mean (positive = gains at starts)">Start &Delta;</th>
<th data-k="consistency" title="median abs deviation of clean laps, s">Consist</th>
<th data-k="stop_lap" title="median first green-flag stop lap">Stop lap</th>
<th data-k="sc_stop_pct" title="share of first stops taken under SC">SC stop %</th>
<th data-k="uc_att" title="undercut situations entered (rival <3s ahead at their stop)">UC att</th>
<th data-k="uc_win_pct" title="share of undercut situations where they emerged ahead">UC win %</th>
<th data-k="crew_delta" title="team pit transit vs event median, s">Crew &Delta;</th>
<th data-k="inlap" title="in-lap cost vs own pace, s (incl. pit-entry transit)">In-lap</th>
<th data-k="outlap" title="out-lap cost vs own pace, s (incl. pit-exit transit)">Out-lap</th>
</tr></thead><tbody></tbody></table>
<div class="note"><b>Reading it:</b> Pace &Delta; &lt; 0 = faster than the field; Quali &Delta; = gap to
pole (s). Top spd &Delta; = speed-trap max vs field median (setup drag profile); Best ST = season-best
trap figure; Tow = p90&minus;median trap speed over racing laps (how much of their speed comes from
slipstream — high tow + low Top spd &Delta; = draggy car that lives in packs). Start &Delta; = average
positions gained on lap 1 vs grid. Stop lap ~6-8 = rushes the window open, 15+ = runs long.
UC win % on few attempts is noisy. In/out-lap costs include each track's pit transit,
so they are each driver's personal pit-loss contribution — lower = better undercut execution.
Campos rows highlighted.</div>
</div>
<div id="tip"></div>
<script>
const P=__DATA__;
const rows=Object.entries(P).map(([n,p])=>({__name:n,...p}));
const $=id=>document.getElementById(id);
function sname(n){const p=n.split(" ");return p[p.length-1]}
// ---------------- scatter ----------------
const M={l:56,r:24,t:14,b:40};
function drawMap(){
  const svg=$("map"),W=svg.clientWidth,H=+svg.getAttribute("height");
  const iw=W-M.l-M.r,ih=H-M.t-M.b;
  const pts=rows.filter(r=>r.deg!=null&&r.races>=3);
  const xs=pts.map(r=>r.pace_delta),ys=pts.map(r=>r.deg);
  const x0=Math.min(...xs)-.08,x1=Math.max(...xs)+.08;
  const y0=Math.min(...ys)-.02,y1=Math.max(...ys)+.02;
  const X=v=>M.l+iw*(v-x0)/(x1-x0), Y=v=>M.t+ih*(v-y0)/(y1-y0);
  let s="";
  for(let gx=Math.ceil(x0*4)/4;gx<=x1;gx+=.25)
    s+=`<line x1="${X(gx)}" y1="${M.t}" x2="${X(gx)}" y2="${M.t+ih}" stroke="var(--grid)"/>`+
       `<text x="${X(gx)}" y="${H-22}" text-anchor="middle">${gx>0?"+":""}${gx.toFixed(2)}</text>`;
  for(let gy=Math.ceil(y0*20)/20;gy<=y1;gy+=.05)
    s+=`<line x1="${M.l}" y1="${Y(gy)}" x2="${M.l+iw}" y2="${Y(gy)}" stroke="var(--grid)"/>`+
       `<text x="${M.l-8}" y="${Y(gy)+4}" text-anchor="end">${gy.toFixed(2)}</text>`;
  if(x0<0&&x1>0)s+=`<line x1="${X(0)}" y1="${M.t}" x2="${X(0)}" y2="${M.t+ih}" stroke="var(--axis)" stroke-width="1.5"/>`;
  s+=`<text x="${M.l+iw/2}" y="${H-5}" text-anchor="middle">race pace vs field (s/lap) — faster &#8592;</text>`;
  s+=`<text transform="rotate(-90 14 ${M.t+ih/2})" x="14" y="${M.t+ih/2}" text-anchor="middle">tyre deg (s/lap) — gentler &#8595;</text>`;
  const labeled=new Set(pts.filter(r=>r.campos).map(r=>r.__name)
    .concat(pts.slice().sort((a,b)=>a.pace_delta-b.pace_delta).slice(0,5).map(r=>r.__name)));
  const labels=[];
  for(const r of pts){
    const c=r.campos?"#3987e5":"#898781";
    s+=`<circle class="pt" data-n="${r.__name}" cx="${X(r.pace_delta)}" cy="${Y(r.deg)}"
        r="${r.campos?7:5}" fill="${c}" stroke="var(--surface)" stroke-width="2"/>`;
    if(labeled.has(r.__name))labels.push({x:X(r.pace_delta)+9,y:Y(r.deg)+4,
      c:r.campos?"#3987e5":"#c3c2b7",t:sname(r.__name)});
  }
  labels.sort((a,b)=>a.y-b.y);
  for(let i=1;i<labels.length;i++)
    if(labels[i].y-labels[i-1].y<12&&Math.abs(labels[i].x-labels[i-1].x)<70)
      labels[i].y=labels[i-1].y+12;
  for(const L of labels)
    s+=`<text class="dl" x="${L.x}" y="${L.y}" fill="${L.c}">${L.t}</text>`;
  svg.innerHTML=s;
}
$("map").addEventListener("mousemove",e=>{
  const el=e.target.closest(".pt");
  const t=$("tip");
  if(!el){t.style.display="none";return}
  const r=rows.find(x=>x.__name===el.dataset.n);
  t.style.display="block";t.style.left=(e.clientX+14)+"px";t.style.top=(e.clientY-10)+"px";
  t.innerHTML=`<b>${r.__name}</b> · ${r.team}<br>pace ${r.pace_delta>0?"+":""}${r.pace_delta.toFixed(3)} s/lap · deg ${r.deg?.toFixed(3)} s/lap<br>stops lap ~${r.stop_lap??"?"} · UC ${r.uc_win_pct??"-"}% of ${r.uc_att}`;
});
$("map").addEventListener("mouseleave",()=>$("tip").style.display="none");
// ---------------- track-section heatmap ----------------
const EVENTS=[];
for(const r of rows)for(const e in (r.tracks||{}))if(!EVENTS.includes(e))EVENTS.push(e);
const sel=$("evsel");
sel.innerHTML=`<option value="season">Season (median)</option>`+
  EVENTS.map(e=>`<option value="${e}">${e.replace(/-/g," ")}</option>`).join("");
const HCOLS=[["s1","S1 &Delta;s",.35,-1],["s2","S2 &Delta;s",.35,-1],["s3","S3 &Delta;s",.35,-1],
["v1","V1 &Delta;km/h",5,1],["v2","V2 &Delta;km/h",5,1],["v3","V3 &Delta;km/h",5,1],
["deg1","Deg S1",.05,-1],["deg2","Deg S2",.05,-1],["deg3","Deg S3",.05,-1]];
function drawHeat(){
  const ev=sel.value;
  const get=r=>ev==="season"?(r.season_sectors||{}):((r.tracks||{})[ev]||{});
  const hr=rows.filter(r=>Object.keys(get(r)).length)
    .sort((a,b)=>a.pace_delta-b.pace_delta);
  $("heat").querySelector("thead").innerHTML=
    `<tr><th style="text-align:left">Driver</th>`+
    HCOLS.map(c=>`<th>${c[1]}</th>`).join("")+`</tr>`;
  const tb=$("heat").querySelector("tbody");tb.innerHTML="";
  for(const r of hr){
    const d=get(r);
    const tr=document.createElement("tr");
    if(r.campos)tr.className="campos";
    let h=`<td>${r.__name}</td>`;
    for(const [k,_,scale,pol] of HCOLS){
      const v=d[k];
      if(v==null){h+=`<td>–</td>`;continue}
      const adv=v*pol;              // pol: -1 lower-is-better, +1 higher-is-better
      const a=Math.min(1,Math.abs(v)/scale)*.5;
      const bg=adv>0?`rgba(57,135,229,${a})`:`rgba(230,103,103,${a})`;
      h+=`<td style="background:${bg}">${k.startsWith("deg")?v.toFixed(3):(v>0?"+":"")+v.toFixed(k.startsWith("v")?1:2)}</td>`;
    }
    tr.innerHTML=h;
    tb.appendChild(tr);
  }
}
sel.onchange=drawHeat;
// ---------------- table ----------------
let sortK="pace_delta",asc=true;
function drawTable(){
  const tb=$("grid").querySelector("tbody");tb.innerHTML="";
  const sorted=rows.slice().sort((a,b)=>{
    const av=a[sortK],bv=b[sortK];
    if(av==null)return 1;if(bv==null)return -1;
    return (av<bv?-1:av>bv?1:0)*(asc?1:-1);});
  const f=(v,d=3,sign=false)=>v==null?"–":(sign&&v>0?"+":"")+(+v).toFixed(d);
  for(const r of sorted){
    const tr=document.createElement("tr");
    if(r.campos)tr.className="campos";
    const pc=r.pace_delta<0?"good":"bad";
    tr.innerHTML=`<td>${r.__name}</td><td>${r.team}</td><td>${r.races}</td>
      <td class="${pc}">${f(r.pace_delta,3,true)}</td><td>${f(r.quali_delta,3,true)}</td>
      <td>${f(r.deg)}</td>
      <td>${f(r.st_delta,1,true)}</td><td>${f(r.st_best,1)}</td><td>${f(r.tow,1)}</td>
      <td>${f(r.start_avg,1,true)}</td>
      <td>${f(r.consistency)}</td><td>${r.stop_lap??"–"}</td><td>${r.sc_stop_pct??"–"}</td>
      <td>${r.uc_att}</td><td>${r.uc_win_pct??"–"}</td><td>${f(r.crew_delta,2,true)}</td>
      <td>${f(r.inlap,1)}</td><td>${f(r.outlap,1)}</td>`;
    tb.appendChild(tr);
  }
}
for(const th of document.querySelectorAll("th")){
  th.onclick=()=>{const k=th.dataset.k;
    if(sortK===k)asc=!asc;else{sortK=k;asc=true}
    drawTable()};
}
addEventListener("resize",drawMap);
drawMap();drawTable();
</script></body></html>
"""


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def print_table(profiles: dict) -> None:
    cols = (f"{'driver':<24s} {'team':<22s} {'R':>2s} {'pace':>7s} {'deg':>6s} "
            f"{'cons':>5s} {'stop':>4s} {'SC%':>4s} {'UC':>3s} {'UCwin':>5s} "
            f"{'crew':>5s} {'in':>5s} {'out':>5s}")
    print(cols)
    fmt = lambda v, w: (f"{v:>{w}}" if v is not None else " " * (w - 1) + "-")
    for drv, p in sorted(profiles.items(), key=lambda x: x[1]["pace_delta"]):
        star = "*" if p["campos"] else " "
        print(f"{star}{drv:<23.23s} {p['team']:<22.22s} {p['races']:>2d} "
              f"{p['pace_delta']:>+7.3f} {fmt(p['deg'], 6)} {fmt(p['consistency'], 5)} "
              f"{fmt(p['stop_lap'], 4)} {fmt(p['sc_stop_pct'], 4)} {p['uc_att']:>3d} "
              f"{fmt(p['uc_win_pct'], 5)} {fmt(p['crew_delta'], 5)} "
              f"{fmt(p['inlap'], 5)} {fmt(p['outlap'], 5)}")


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat rivals")
    p.add_argument("--db", type=Path, default=Path("data/f2_2026.sqlite"))
    p.add_argument("--json", type=Path)
    args = p.parse_args(argv)
    profiles = profile_season(args.db)
    print_table(profiles)
    if args.json:
        args.json.write_text(json.dumps(profiles, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
