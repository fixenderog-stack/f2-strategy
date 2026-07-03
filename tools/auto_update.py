"""Unattended weekend pipeline (Task Scheduler, every 2h through Wed 2026-07-08).

Idempotent each run:
  1. fetch any newly published Silverstone FIA timing PDFs (F2 + F3)
  2. if anything new: rebuild both current-season DBs
  3. GRID hunt (works Saturday, before any race doc exists):
       a) q0 classification PDF in the timing pack, else
       b) the FIA decision-documents 2026 season page (the active event's docs
          are inlined there; quali classification is posted within the hour)
     -> when a grid appears (and changes), run the Monte Carlo for both Campos
        cars with the REAL grid -> SUNDAY_PLAN.md + site/plan-silverstone.html
  4. if anything changed: rebuild the site and deploy to Vercel
Logged by the .ps1 wrapper into logs/auto_update.log.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVENT = "silverstone"
DEADLINE = dt.datetime(2026, 7, 9, 6, 0)
DOCS_PAGE = ("https://www.fia.com/documents/championships/"
             "formula-2-championship-44/season/season-2026-2072")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
NTFY_TOPIC = "f2strat-campos-x7q2m9"   # private-ish; subscribe in the ntfy app
SITE = "https://f2strat.vercel.app"


def notify(title: str, msg: str, url: str | None = None) -> None:
    """Push to the founder's phone via ntfy.sh (no account needed)."""
    try:
        import requests
        headers = {"Title": title.encode("utf-8"), "Tags": "checkered_flag"}
        if url:
            headers["Click"] = url
        requests.post(f"https://ntfy.sh/{NTFY_TOPIC}", data=msg.encode("utf-8"),
                      headers=headers, timeout=15)
    except Exception as exc:  # noqa: BLE001
        log(f"ntfy failed: {exc!r}")


def log(msg: str) -> None:
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def run(cmd, cwd=None) -> int:
    r = subprocess.run(cmd, cwd=cwd or ROOT, shell=isinstance(cmd, str),
                       capture_output=True, text=True)
    if r.returncode != 0:
        log(f"FAIL rc={r.returncode}: {cmd} :: {(r.stderr or r.stdout)[-300:]}")
    return r.returncode


def dir_state(*dirs: Path) -> str:
    h = hashlib.sha256()
    for d in dirs:
        for p in sorted(d.glob("*.pdf")) if d.exists() else []:
            h.update(p.name.encode())
    return h.hexdigest()[:16]


def find_grid() -> tuple[dict[int, int], str] | None:
    """(car -> grid_pos, source) from the quali classification, if published."""
    from f2strat.fia.parse import parse_quali_classification
    # a) event-timing pack
    f2dir = ROOT / "data/pdfs/2026" / EVENT
    for p in sorted(f2dir.glob("*q0*classification*.pdf")) if f2dir.exists() else []:
        rows = parse_quali_classification(p)
        if len(rows) >= 15:
            return {r["car"]: r["pos"] for r in rows}, f"timing pack {p.name}"
    # b) decision documents (active event inlined on the season page)
    try:
        import requests
        html = requests.get(DOCS_PAGE, headers=UA, timeout=30).text
        links = re.findall(
            r'href="(/system/files/decision-document/[^"]*quali[^"]*classification[^"]*\.pdf)"',
            html, re.I)
        for link in dict.fromkeys(links):
            if "silverstone" not in link.lower() and EVENT not in link.lower():
                continue
            dest = ROOT / "logs" / ("dd_" + link.rsplit("/", 1)[-1])
            r = requests.get("https://www.fia.com" + link, headers=UA, timeout=60)
            if r.status_code == 200 and r.content.startswith(b"%PDF"):
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(r.content)
                rows = parse_quali_classification(dest)
                if len(rows) >= 15:
                    return {r_["car"]: r_["pos"] for r_ in rows}, f"decision doc {link}"
    except Exception as exc:  # noqa: BLE001 — unattended: log and carry on
        log(f"decision-doc grid hunt failed: {exc!r}")
    return None


def main() -> int:
    if dt.datetime.now() > DEADLINE:
        log("past deadline — idle")
        return 0
    deploy_needed = False

    f2dir = ROOT / "data/pdfs/2026" / EVENT
    f3dir = ROOT / "data/pdfs-f3/2026" / EVENT
    before = dir_state(f2dir, f3dir)
    run([sys.executable, "-m", "f2strat", "fetch-pdfs", "--year", "2026",
         "--events", EVENT])
    run([sys.executable, "-m", "f2strat", "fetch-pdfs", "--series", "f3",
         "--year", "2026", "--events", EVENT, "--out", "data/pdfs-f3"])
    after = dir_state(f2dir, f3dir)
    changed = after != before
    log(f"pdf state {before} -> {after} ({'NEW FILES' if changed else 'no change'})")

    if changed:
        (ROOT / "data/f2_2026.sqlite").unlink(missing_ok=True)
        (ROOT / "data/f3_2026.sqlite").unlink(missing_ok=True)
        run([sys.executable, "-m", "f2strat", "build-db", "--year", "2026",
             "--db", "data/f2_2026.sqlite"])
        run([sys.executable, "-m", "f2strat", "build-db", "--year", "2026",
             "--pdfs", "data/pdfs-f3", "--db", "data/f3_2026.sqlite"])
        log("DBs rebuilt")
        deploy_needed = True

    # --- FP long-run report the moment practice laptimes land --------------- #
    if changed and list(f2dir.glob("*p0*laptimes*.pdf")):
        rc = run([sys.executable, "-m", "f2strat", "fp", "--event", EVENT,
                  "--year", "2026", "--html", "site/fp-silverstone.html"])
        log(f"FP report rc={rc} -> site/fp-silverstone.html")
        deploy_needed = True
        notify("F2 FP long-run analysis ready", "Friday long-run read is up.",
               f"{SITE}/fp-silverstone.html")

    # per-session competitive-analysis reports, both series (idempotent: state file)
    if changed:
        import json as _json
        state_f = ROOT / "logs" / "report_state.json"
        state = {}
        if state_f.exists():
            try:
                state = _json.loads(state_f.read_text())
            except ValueError:
                state = {}
        probes = {("f2", "p0"): f2dir.glob("*p0*laptimes*.pdf"),
                  ("f2", "q0"): f2dir.glob("*q0*classification*.pdf"),
                  ("f2", "r1"): f2dir.glob("*r1*historychart*.pdf"),
                  ("f2", "r2"): f2dir.glob("*r2*historychart*.pdf"),
                  ("f3", "p0"): f3dir.glob("*p0*laptimes*.pdf"),
                  ("f3", "q0"): f3dir.glob("*q0*classification*.pdf"),
                  ("f3", "r1"): f3dir.glob("*r1*historychart*.pdf"),
                  ("f3", "r2"): f3dir.glob("*r2*historychart*.pdf")}
        for (series, sess), g in probes.items():
            key = f"{series}-{sess}"
            if list(g) and not state.get(key):
                rc = run([sys.executable, "-m", "f2strat", "report",
                          "--event", EVENT, "--session", sess, "--series", series,
                          "--html", f"site/report-{series}-{EVENT}-{sess}.html",
                          "--pdf", f"site/report-{series}-{EVENT}-{sess}.pdf"])
                log(f"report {key} rc={rc}")
                if rc == 0:
                    state[key] = True
                    deploy_needed = True
                    notify(f"{series.upper()} {sess} report ready",
                           f"Silverstone {series.upper()} "
                           f"{ {'p0':'practice','q0':'qualifying','r1':'sprint','r2':'feature'}[sess] } "
                           "competitive analysis is up.",
                           f"{SITE}/report-{series}-{EVENT}-{sess}.html")
        state_f.parent.mkdir(exist_ok=True)
        state_f.write_text(_json.dumps(state))

    if changed and list(f3dir.glob("*p0*laptimes*.pdf")):
        rc = run([sys.executable, "-m", "f2strat", "fp", "--event", EVENT,
                  "--year", "2026", "--db", "data/f3_2026.sqlite",
                  "--html", "site/fp-silverstone-f3.html"])
        log(f"F3 FP report rc={rc} -> site/fp-silverstone-f3.html")
        deploy_needed = True

    # --- Sunday plan the moment the real grid exists ------------------------ #
    got = find_grid()
    if got:
        grid, source = got
        marker = ROOT / "logs" / "plan_grid_hash.txt"
        ghash = hashlib.sha256(str(sorted(grid.items())).encode()).hexdigest()[:12]
        if not marker.exists() or marker.read_text() != ghash:
            log(f"grid found via {source} ({len(grid)} cars) — running MC plan")
            from f2strat.sim.montecarlo import evaluate
            db = ROOT / "data/f2_2026.sqlite"
            lines = ["# Silverstone 2026 feature — Campos Sunday plan",
                     f"generated {dt.datetime.now():%Y-%m-%d %H:%M} · REAL grid "
                     f"({source}) · one-stop policies ranked by expected points\n"]
            for car in (6, 5):
                res = evaluate(db, ROOT / "data/f2.sqlite", EVENT, car,
                               sims=800, grid_override=grid)
                lines += [f"\n## Car #{car} (grid P{grid.get(car, '?')})\n",
                          "| target | reactSC | E[pts] | meanPos | P(win) | "
                          "P(podium) | P(points) | p5-p95 |",
                          "|---|---|---|---|---|---|---|---|"]
                lines += [f"| {r['target']} | {r['react_sc']} | {r['exp_points']} "
                          f"| {r['mean_pos']} | {r['p_win']:.0%} | {r['p_podium']:.0%} "
                          f"| {r['p_points']:.0%} | {r['p5']}-{r['p95']} |"
                          for r in res[:8]]
            md = "\n".join(lines)
            (ROOT / "SUNDAY_PLAN.md").write_text(md, encoding="utf-8")
            (ROOT / "site").mkdir(exist_ok=True)
            (ROOT / "site/plan-silverstone.html").write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<meta name='robots' content='noindex'><title>Silverstone plan"
                "</title></head><body style='background:#0d0d0d;color:#c3c2b7;"
                "font:14px/1.6 system-ui;padding:28px'><pre>" + md +
                "</pre></body></html>", encoding="utf-8")
            from f2strat.reports import write_pdf
            write_pdf(md, ROOT / "site/plan-silverstone.pdf", "Sunday plan")
            marker.parent.mkdir(exist_ok=True)
            marker.write_text(ghash)
            log("SUNDAY_PLAN.md + site/plan-silverstone.html + .pdf written")
            deploy_needed = True
            notify("Sunday strategy plan ready",
                   "MC plan from the real qualifying grid is up.",
                   f"{SITE}/plan-silverstone.html")

    if deploy_needed:
        run([sys.executable, "build_site.py"])
        rc = run("vercel deploy --prod --yes", cwd=ROOT / "site")
        log(f"site rebuilt + deploy rc={rc}")
    log("run complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
