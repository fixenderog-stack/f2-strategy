"""Generate a self-contained HTML race-replay viewer (double-click to open).

Replays a Feature race from the lap DB like a live pit-wall screen: timing
tower (pos/gap/interval/last/pits), track-status banner, rolling pit-window
advice (same logic as the live loop: priors -> online deg), and a progressive
gap-to-leader chart. All data is embedded — no server, no dependencies.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from f2strat.models.fit import load_session, slow_laps
from f2strat.sim.replay import LiveView, _track_priors, advise_window
from f2strat.sim.race import EARLIEST_STOP_LAP


def build_payload(db: Path, event: str, prior_db: Path | None,
                  team: str | None = None,
                  profiles: dict[str, dict] | None = None,
                  sc_risk_all: dict | None = None,
                  advise: bool = True) -> dict:
    # advise=False: series without a mandatory stop (F3) — team tags and
    # highlighting stay, but pit-window advice/flags would be meaningless
    con = sqlite3.connect(db)
    sid, laps, stops = load_session(con, event, "r2")
    year, circuit = con.execute(
        "SELECT year, event FROM sessions WHERE id=?", (sid,)).fetchone()
    drivers = {car: {"name": name, "team": team_} for car, name, team_ in con.execute(
        "SELECT car, driver, team FROM drivers WHERE session_id=?", (sid,))}
    tcars = []
    if team:
        from f2strat.sim.replay import team_cars
        tcars = team_cars(con, sid, team)
    con.close()

    n_laps = max(max(cl) for cl in laps.values())
    sc = slow_laps(laps)
    prior_deg, pit_loss = _track_priors(event, prior_db)
    tyres = None
    cpath = Path("data/compounds.json")
    if cpath.exists():
        try:
            tyres = json.loads(cpath.read_text(encoding="utf-8")).get(
                f"{year}-{event}")
        except ValueError:
            pass

    # cumulative times -> gap-to-leader series (leader = min cum at that lap count)
    cum: dict[int, list] = {}
    for car, cl in laps.items():
        run, out = 0.0, []
        for lap in range(1, n_laps + 1):
            if lap in cl:
                run += cl[lap]["t"]
                out.append(round(run, 3))
            else:
                out.append(None)
        cum[car] = out
    lead = [min((c[i] for c in cum.values() if c[i] is not None), default=None)
            for i in range(n_laps)]
    gaps = {car: [round(c[i] - lead[i], 3) if c[i] is not None and lead[i] is not None
                  else None for i in range(n_laps)] for car, c in cum.items()}

    # per-lap frames: standings + advice (advice via the live view, data <= N)
    view = LiveView(laps, stops)
    advisor = None
    if tcars and advise:
        from f2strat.models.scrisk import canon, sc_stats
        from f2strat.strategy import TeamAdvisor
        if profiles is None:
            from f2strat.rivals import profile_season
            profiles = profile_season(db)
        if sc_risk_all is None:
            sc_risk_all = sc_stats([db, prior_db])
        car_prof = {c: profiles.get(v["name"], {}) for c, v in drivers.items()}
        advisor = TeamAdvisor(view, n_laps, tcars, prior_deg, pit_loss,
                              profiles=car_prof,
                              sc_risk=sc_risk_all.get(canon(event)))
    frames = []
    base = None
    import statistics
    for N in range(1, n_laps + 1):
        view.advance()
        if base is None and N >= 4:
            greens = [r["t"] for c in view.cars()
                      for lap, r in view.car_laps(c).items()
                      if 2 <= lap <= N and not r["pit"] and lap not in sc]
            if len(greens) >= 10:
                base = statistics.median(greens) - 0.10 * N
        # one-stop race: the window advice and SC alert are only meaningful
        # while OUR cars still owe their mandatory stop (team-scoped when a
        # team is configured; otherwise while anyone is yet to stop)
        team_pending = ([c for c in tcars if not view.stops_done(c)
                         and view.car_laps(c) and max(view.car_laps(c)) >= N - 1]
                        if tcars else None)   # pending AND still running
        if not advise:
            team_pending = []
        advice = None
        if advise and base is not None and N < n_laps - 2 and (
                team_pending is None or team_pending):
            w = advise_window(view, n_laps, pit_loss, base, prior_deg)
            if w:
                advice = list(w)

        on_lap, behind = [], []
        for car, cl in laps.items():
            if N in cl:
                on_lap.append((cl[N]["pos"], car))
            else:
                done = [l for l in cl if l <= N]
                if done and max(done) >= N - 2:
                    behind.append((-max(done), car))
        rows = []
        for pos, car in sorted(on_lap):
            r = laps[car][N]
            rows.append({
                "car": car, "pos": pos,
                "gap": r["gap_text"] or ("LEADER" if pos == 1 else ""),
                "last": r["t"], "pit": r["pit"],
                "stops": len([l for l in stops.get(car, []) if l <= N]),
            })
        for _, car in sorted(behind):
            done = max(l for l in laps[car] if l <= N)
            rows.append({"car": car, "pos": len(rows) + 1,
                         "gap": f"+{N - done} LAP", "last": laps[car][done]["t"],
                         "pit": 0,
                         "stops": len([l for l in stops.get(car, []) if l <= N])})
        unstopped = [r["car"] for r in rows if r["stops"] == 0]
        alert_pool = team_pending if team_pending is not None else unstopped
        flags = advisor.evaluate(N in sc, base) if advisor else []
        frames.append({
            "lap": N, "sc": N in sc, "advice": advice,
            "scAlert": bool(N in sc and N >= EARLIEST_STOP_LAP and alert_pool),
            "teamPending": team_pending,
            "rows": rows,
            "flags": [{"car": f["car"], "type": f["type"], "msg": f["msg"],
                       "urgent": f["urgent"]} for f in flags],
        })

    final = frames[-1]["rows"]
    top5 = [r["car"] for r in final[:5]]
    highlight = tcars + [c for c in top5 if c not in tcars]
    return {
        "event": event, "year": year, "nLaps": n_laps,
        "series": "F3" if "f3" in str(db).lower() else "F2",
        "tyres": ({"prime": tyres["prime"], "option": tyres["option"]}
                  if tyres else None),
        "leadCum": [round(x, 3) if x is not None else None for x in lead],
        "priorDeg": prior_deg, "pitLoss": pit_loss,
        "team": team, "teamCars": tcars,
        "drivers": {str(k): v for k, v in drivers.items()},
        "gaps": {str(k): v for k, v in gaps.items()},
        "frames": frames, "defaultHighlight": highlight[:5],
        "stops": {str(k): v for k, v in stops.items()},
    }


def render_html(payload: dict) -> str:
    data = json.dumps(payload, separators=(",", ":"))
    title = (f"{payload.get('series', 'F2')} {payload['event']} "
             f"{payload['year']} — Feature race replay")
    return HTML_TEMPLATE.replace("__TITLE__", title).replace("__DATA__", data)


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{
  --page:#0d0d0d; --surface:#1a1a19; --ink:#ffffff; --ink2:#c3c2b7;
  --muted:#898781; --grid:#2c2c2a; --axis:#383835;
  --s1:#3987e5; --s2:#199e70; --s3:#c98500; --s4:#9085e9; --s5:#e66767;
  --warn:#fab219; --good:#0ca30c; --ring:rgba(255,255,255,.10);
}
*{box-sizing:border-box;margin:0}
body{background:var(--page);color:var(--ink);
  font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px}
h1{font-size:17px;font-weight:600;margin-bottom:2px}
.sub{color:var(--muted);font-size:12px;margin-bottom:12px}
.wrap{display:grid;grid-template-columns:minmax(330px,380px) 1fr;gap:14px;max-width:1280px;margin:0 auto}
.panel{background:var(--surface);border:1px solid var(--ring);border-radius:10px;padding:12px}
.controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
button,select{background:var(--surface);color:var(--ink);border:1px solid var(--ring);
  border-radius:7px;padding:6px 14px;font:inherit;cursor:pointer}
button:hover{border-color:var(--muted)}
input[type=range]{flex:1;min-width:160px;accent-color:var(--s1)}
.lapbig{font-size:20px;font-weight:600;min-width:110px;font-variant-numeric:tabular-nums}
.status{padding:3px 12px;border-radius:6px;font-weight:700;font-size:12px;letter-spacing:.06em}
.status.green{background:rgba(12,163,12,.15);color:var(--good)}
.status.sc{background:rgba(250,178,25,.16);color:var(--warn)}
.advice{font-size:12.5px;color:var(--ink2);margin-top:8px;border-top:1px solid var(--grid);padding-top:8px}
.advice b{color:var(--ink)}
.alert{color:var(--warn);font-weight:600}
.pw{margin-top:12px}
.pw h2{font-size:12px;letter-spacing:.08em;color:var(--muted);text-transform:uppercase;margin-bottom:6px}
.pwlog{max-height:300px;overflow-y:auto;font-size:12px}
.pwitem{padding:5px 8px;border-left:3px solid var(--axis);margin-bottom:5px;
  background:rgba(255,255,255,.02);border-radius:0 6px 6px 0;color:var(--ink2)}
.pwitem b{color:var(--ink)}
.pwitem.urgent{border-left-color:var(--warn)}
.pwitem.urgent .pwtype{color:var(--warn)}
.pwtype{font-weight:700;font-size:10.5px;letter-spacing:.05em}
.pwlap{color:var(--muted);font-variant-numeric:tabular-nums}
.teamtag{font-size:9.5px;font-weight:700;letter-spacing:.05em;color:var(--s1);
  border:1px solid var(--s1);border-radius:4px;padding:0 4px;margin-left:5px;vertical-align:1px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{color:var(--muted);font-size:10.5px;text-transform:uppercase;letter-spacing:.07em;
  text-align:left;padding:3px 6px;border-bottom:1px solid var(--axis)}
td{padding:2.5px 6px;border-bottom:1px solid var(--grid);font-size:12.8px;white-space:nowrap}
tr.hl td:first-child{border-left:3px solid var(--hlc)}
tr{cursor:pointer} tr:hover td{background:rgba(255,255,255,.03)}
.chip{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px;vertical-align:1px}
.pit{color:var(--warn);font-weight:700;font-size:10.5px}
.num{color:var(--muted)}
svg text{font:11px system-ui,-apple-system,"Segoe UI",sans-serif;fill:var(--muted)}
svg .dl{font-weight:600;font-size:11.5px}
.legendnote{color:var(--muted);font-size:11.5px;margin-top:6px}
#tip{position:fixed;pointer-events:none;background:#242423;border:1px solid var(--ring);
  border-radius:7px;padding:6px 9px;font-size:12px;display:none;z-index:9;color:var(--ink2)}
#tip b{color:var(--ink)}
@media(max-width:900px){.wrap{grid-template-columns:1fr}}
</style></head><body>
<h1 id="title"></h1>
<div class="sub" id="subtitle"></div>
<div class="controls panel">
  <button id="play">&#9654; Play</button>
  <select id="speed"><option value="3">1&times;</option><option value="1.5" selected>2&times;</option>
  <option value="0.7">4&times;</option><option value="0.28">10&times;</option></select>
  <input type="range" id="lap" min="1" step="0.02" value="1">
  <span class="lapbig" id="lapLabel"></span>
  <span class="status green" id="status">GREEN</span>
</div>
<div class="wrap">
  <div class="panel">
    <table id="tower"><thead><tr>
      <th>P</th><th>Driver</th><th>Gap</th><th>Last</th><th>Stops</th>
    </tr></thead><tbody></tbody></table>
    <div class="legendnote">Click a row to highlight it on the chart (up to 5).</div>
    <div class="advice" id="advice"></div>
    <div class="pw" id="pitwall" style="display:none">
      <h2 id="pwTitle">Pit wall</h2>
      <div class="pwlog" id="pwLog"></div>
    </div>
  </div>
  <div class="panel">
    <svg id="chart" width="100%" height="560" role="img" aria-label="Gap to leader per lap"></svg>
    <div class="legendnote">Gap to leader (s) — leader at top; SC laps shaded. Hover for values.</div>
  </div>
</div>
<div id="tip"></div>
<script>
const D=__DATA__;
const COLORS=["var(--s1)","var(--s2)","var(--s3)","var(--s4)","var(--s5)"];
const RAWC=["#3987e5","#199e70","#c98500","#9085e9","#e66767"];
// pos is a FLOAT race position in laps (1..nLaps): playback interpolates
// between lap boundaries so the race re-runs continuously, not in lap steps.
let pos=1, playing=false, lastTs=null, towerTs=0, hl=[...D.defaultHighlight];
const $=id=>document.getElementById(id);
$("title").textContent=`${D.series||"F2"} ${cap(D.event)} ${D.year} — Feature race replay`;
$("subtitle").textContent=`${D.nLaps} laps${D.tyres?` · Pirelli ${D.tyres.prime}/${D.tyres.option}`:""} · prior deg ${D.priorDeg[0].toFixed(2)}/${D.priorDeg[1].toFixed(2)} s/lap · pit loss ${D.pitLoss.toFixed(1)}s · data: FIA timing PDFs`;
$("lap").max=D.nLaps;
function cap(s){return s.replace(/(^|-)\w/g,m=>m.toUpperCase()).replace(/-/g," ")}
function sname(car){const d=D.drivers[car];if(!d)return "#"+car;
  const p=d.name.split(" ");return p[p.length-1]}
function fmt(t){if(t==null)return "";const m=Math.floor(t/60),s=(t-60*m).toFixed(3);
  return m?`${m}:${s.padStart(6,"0")}`:s}
function clock(t){if(t==null)return "";const h=Math.floor(t/3600),m=Math.floor(t%3600/60),s=Math.floor(t%60);
  return (h?h+":":"")+String(m).padStart(2,"0")+":"+String(s).padStart(2,"0")}
const lapNo=()=>Math.min(D.nLaps,Math.max(1,Math.floor(pos)));
const frame=()=>D.frames[lapNo()-1];
function colorOf(car){const i=hl.indexOf(car);return i<0?null:i%COLORS.length}
function interp(arr,p){          // linear interpolation across lap boundaries
  const i=Math.floor(p)-1, f=p-Math.floor(p), a=arr[i];
  if(a==null)return null;
  const b=(f>0&&i+1<arr.length)?arr[i+1]:null;
  return b==null?a:a+f*(b-a);
}
const gapAt=(car,p)=>D.gaps[car]?interp(D.gaps[car],p):null;

function towerRows(){
  // structure (who's classified, laps-down, PIT, stops) from the lap frame;
  // ORDER and gap numbers from the interpolated live gaps -> fluid position swaps
  const rows=frame().rows.map(r=>({...r}));
  for(const r of rows){
    if(!String(r.gap).includes("LAP")){
      const g=gapAt(r.car,pos);
      if(g!=null)r.g=g;
    }
  }
  const withG=rows.filter(r=>r.g!=null).sort((a,b)=>a.g-b.g);
  const rest=rows.filter(r=>r.g==null);
  const out=[...withG,...rest];
  out.forEach((r,i)=>{r.pos=i+1;
    if(r.g!=null)r.gap=i===0?"LEADER":"+"+(r.g-out[0].g).toFixed(1);});
  return out;
}
function drawTower(){
  const tb=$("tower").querySelector("tbody");tb.innerHTML="";
  for(const r of towerRows()){
    const tr=document.createElement("tr");
    const ci=colorOf(r.car);
    if(ci!=null){tr.className="hl";tr.style.setProperty("--hlc",COLORS[ci]);}
    const tag=(D.teamCars||[]).includes(r.car)?`<span class="teamtag">${D.team.toUpperCase()}</span>`:"";
    tr.innerHTML=`<td>${r.pos}</td>
      <td>${ci!=null?`<span class="chip" style="background:${COLORS[ci]}"></span>`:""}`+
      `${sname(r.car)} <span class="num">#${r.car}</span>${tag}${r.pit?` <span class="pit">PIT</span>`:""}</td>
      <td>${r.gap}</td><td>${fmt(r.last)}</td><td>${r.stops||""}</td>`;
    tr.onclick=()=>{const i=hl.indexOf(r.car);
      if(i>=0)hl.splice(i,1);else{if(hl.length>=5)hl.shift();hl.push(r.car);}
      render(true)};
    tb.appendChild(tr);
  }
}
let lastPanelLap=0;
function drawStatus(){
  const f=frame(),el=$("status");
  el.textContent=f.sc?"SC / SLOW":"GREEN";
  el.className="status "+(f.sc?"sc":"green");
  let a="";
  if(f.advice)a+=`Pit-window advice (free-track): <b>laps ${f.advice[0]}–${f.advice[1]}</b>`;
  if(f.scAlert)a+=`${a?" &nbsp;·&nbsp; ":""}<span class="alert">&#9888; SC and our stop pending — cheap stop NOW</span>`;
  if(lapNo()<=6)a+=`${a?" &nbsp;·&nbsp; ":""}mandatory-stop window opens after 6 laps`;
  if(f.teamPending&&!f.teamPending.length&&lapNo()>6)
    a+=`${a?" &nbsp;·&nbsp; ":""}mandatory stop done for both cars — one-stop race complete`;
  $("advice").innerHTML=a||"&nbsp;";
}
function drawPitwall(){
  if(!(D.teamCars||[]).length)return;
  $("pitwall").style.display="block";
  $("pwTitle").textContent=`${D.team} pit wall — ${D.teamCars.map(c=>sname(c)+" #"+c).join(" · ")}`;
  const items=[];
  for(let i=lapNo()-1;i>=0;i--)
    for(const f of (D.frames[i].flags||[]))
      items.push({lap:i+1,...f});
  $("pwLog").innerHTML=items.length?items.map(f=>
    `<div class="pwitem${f.urgent?" urgent":""}">
      <span class="pwlap">L${f.lap}</span> <b>${sname(f.car)}</b>
      <span class="pwtype">${f.type.replace(/_/g," ")}</span><br>${f.msg}</div>`).join("")
    :`<div class="pwitem">no calls yet — window opens after 6 laps</div>`;
}
const M={l:46,r:86,t:12,b:26};
function ymaxNow(){
  let m=10;
  const upto=Math.ceil(pos);
  for(const c in D.gaps)for(let i=0;i<upto;i++){
    const g=D.gaps[c][i];if(g!=null&&g<9000)m=Math.max(m,g);}
  return Math.min(m,150)*1.04;
}
function drawChart(){
  const svg=$("chart"),W=svg.clientWidth,H=+svg.getAttribute("height");
  const iw=W-M.l-M.r, ih=H-M.t-M.b;
  const ymax=ymaxNow();
  const X=l=>M.l+iw*(l-1)/Math.max(1,D.nLaps-1);
  const Y=g=>M.t+ih*Math.min(g,ymax)/ymax;
  let s="";
  for(const f of D.frames)if(f.sc&&f.lap<=pos)
    s+=`<rect x="${X(Math.max(1,f.lap-.5))}" y="${M.t}" width="${X(Math.min(pos,f.lap+.5))-X(Math.max(1,f.lap-.5))}" height="${ih}" fill="#fab219" opacity="0.07"/>`;
  for(let g=0;g<=ymax;g+=ymax>60?20:10)
    s+=`<line x1="${M.l}" y1="${Y(g)}" x2="${M.l+iw}" y2="${Y(g)}" stroke="var(--grid)"/>`+
       `<text x="${M.l-6}" y="${Y(g)+4}" text-anchor="end">${g}</text>`;
  for(let l=5;l<=D.nLaps;l+=5)
    s+=`<text x="${X(l)}" y="${H-8}" text-anchor="middle">${l}</text>`;
  s+=`<line x1="${M.l}" y1="${M.t}" x2="${M.l}" y2="${M.t+ih}" stroke="var(--axis)"/>`;
  const others=[],hls=[],labels=[];
  for(const c in D.gaps)(colorOf(+c)==null?others:hls).push(c);
  const nFull=lapNo();
  for(const grp of [others,hls])for(const c of grp){
    const ci=colorOf(+c);
    let d="",last=null;
    for(let i=0;i<nFull;i++){const g=D.gaps[c][i];
      if(g==null||g>ymax*1.6){d+="M";continue}
      d+=(d.endsWith("M")||!d?`M${X(i+1)},${Y(g)}`:`L${X(i+1)},${Y(g)}`);last=[i+1,g];}
    // partial segment to the current fractional position
    if(pos>nFull&&last&&last[0]===nFull){
      const gi=gapAt(+c,pos);
      if(gi!=null&&gi<=ymax*1.6){d+=`L${X(pos)},${Y(gi)}`;last=[pos,gi];}
    }
    d=d.replace(/M+$/,"");if(!d)continue;
    s+=`<path d="${d}" fill="none" stroke="${ci==null?"var(--axis)":RAWC[ci]}"
        stroke-width="${ci==null?1.2:2}" opacity="${ci==null?.55:1}"/>`;
    if(ci!=null&&last)labels.push({x:X(last[0])+5,y:Y(last[1])+4,ci,name:sname(+c)});
  }
  // stagger colliding end-labels (min 13px vertical separation)
  labels.sort((a,b)=>a.y-b.y);
  for(let i=1;i<labels.length;i++)
    if(labels[i].y-labels[i-1].y<13)labels[i].y=labels[i-1].y+13;
  for(const L of labels)
    s+=`<text class="dl" x="${L.x}" y="${L.y}" fill="${RAWC[L.ci]}">${L.name.slice(0,11)}</text>`;
  s+=`<line x1="${X(pos)}" y1="${M.t}" x2="${X(pos)}" y2="${M.t+ih}" stroke="var(--ink2)" opacity=".35" stroke-dasharray="3 4"/>`;
  svg.innerHTML=s;
}
function render(force){
  $("lap").value=pos;
  const rc=interp(D.leadCum,pos);
  $("lapLabel").textContent=`LAP ${lapNo()} / ${D.nLaps}${rc!=null?" · "+clock(rc):""}`;
  drawChart();
  const now=performance.now();
  if(force||now-towerTs>120){          // tower/panels at ~8Hz, chart at full fps
    towerTs=now;
    drawTower();drawStatus();drawPitwall();
  }
}
function stopPlay(){playing=false;lastTs=null;$("play").innerHTML="&#9654; Play";}
function tick(ts){
  if(!playing)return;
  if(lastTs==null)lastTs=ts;
  const dt=(ts-lastTs)/1000;lastTs=ts;
  pos=Math.min(D.nLaps,pos+dt/(+$("speed").value));
  render();
  if(pos>=D.nLaps){render(true);stopPlay();return}
  requestAnimationFrame(tick);
}
$("lap").oninput=e=>{pos=+e.target.value;render(true)};
$("play").onclick=()=>{
  if(playing){stopPlay();return}
  if(pos>=D.nLaps)pos=1;
  playing=true;$("play").innerHTML="&#10074;&#10074; Pause";
  requestAnimationFrame(tick);
};
// hover tooltip on the chart
$("chart").addEventListener("mousemove",e=>{
  const svg=$("chart"),r=svg.getBoundingClientRect();
  const iw=r.width-M.l-M.r;
  const lap=Math.round(1+(e.clientX-r.left-M.l)/iw*(D.nLaps-1));
  if(lap<1||lap>pos+0.5){$("tip").style.display="none";return}
  const ymax=ymaxNow();
  const ih=+svg.getAttribute("height")-M.t-M.b;
  const gy=(e.clientY-r.top-M.t)/ih*ymax;
  let best=null;
  for(const c of hl){const g=D.gaps[c]?.[lap-1];
    if(g!=null&&(best==null||Math.abs(g-gy)<Math.abs(best[1]-gy)))best=[c,g];}
  if(!best){$("tip").style.display="none";return}
  const t=$("tip");t.style.display="block";
  t.style.left=(e.clientX+14)+"px";t.style.top=(e.clientY-10)+"px";
  t.innerHTML=`<b>${sname(+best[0])}</b> · lap ${lap}<br>gap to leader ${best[1].toFixed(1)}s`;
});
$("chart").addEventListener("mouseleave",()=>$("tip").style.display="none");
addEventListener("resize",()=>render(true));
render(true);
</script></body></html>
"""


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat viewer")
    p.add_argument("--db", type=Path, default=Path("data/f2.sqlite"))
    p.add_argument("--prior-db", type=Path, default=None)
    p.add_argument("--event", required=True)
    p.add_argument("--team", default="campos",
                   help="team pattern for the pit-wall panel ('' to disable)")
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args(argv)
    payload = build_payload(args.db, args.event, args.prior_db,
                            team=args.team or None)
    out = args.out or Path(f"replay_{args.event}_{payload['year']}.html")
    out.write_text(render_html(payload), encoding="utf-8")
    print(f"[viewer] wrote {out} — double-click to open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
