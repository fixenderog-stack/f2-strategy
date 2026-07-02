"""Build the SQLite lap database from downloaded FIA timing PDFs.

Tables:
  sessions(id, year, event, session_code, session_name)      r1=Sprint r2=Feature
  drivers(session_id, car, driver, team)
  laps(session_id, car, lap, pos, gap_s, gap_text, laptime_s, pit)
  pitstops(session_id, car, lap, stop, duration_s, tod)

`laps.pit` is 1 when the history chart printed PIT in the gap column (in-lap).
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from f2strat.fia.parse import (parse_classification, parse_history_chart,
                               parse_max_speeds, parse_pitstop_summary,
                               parse_quali_classification, parse_sector_analysis,
                               parse_session_laptimes)

FN_RE = re.compile(
    r"^(?P<year>\d{4})_(?P<rnd>\d+)_(?P<country>[a-z]+)_f[23]_(?P<sess>[pqr]\d)_timing_"
    r"(?P<doc>[a-z]+)_v\d+\.pdf$")

SESSION_NAMES = {"r1": "Sprint Race", "r2": "Feature Race",
                 "q0": "Qualifying", "p0": "Practice"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  year INT, event TEXT, round INT, country TEXT,
  session_code TEXT, session_name TEXT,
  UNIQUE(year, event, session_code));
CREATE TABLE IF NOT EXISTS drivers(
  session_id INT, car INT, driver TEXT, team TEXT,
  UNIQUE(session_id, car));
CREATE TABLE IF NOT EXISTS laps(
  session_id INT, car INT, lap INT, pos INT,
  gap_s REAL, gap_text TEXT, laptime_s REAL, pit INT DEFAULT 0,
  UNIQUE(session_id, car, lap));
CREATE TABLE IF NOT EXISTS pitstops(
  session_id INT, car INT, lap INT, stop INT, duration_s REAL, tod TEXT,
  UNIQUE(session_id, car, stop));
CREATE TABLE IF NOT EXISTS sectors(
  session_id INT, car INT, lap INT,
  s1 REAL, s2 REAL, s3 REAL, v1 REAL, v2 REAL, v3 REAL, laptime_s REAL,
  UNIQUE(session_id, car, lap));
CREATE TABLE IF NOT EXISTS speeds(
  session_id INT, car INT, trap TEXT, kmh REAL,
  UNIQUE(session_id, car, trap));
CREATE TABLE IF NOT EXISTS grid(
  session_id INT, car INT, grid_pos INT, quali_best_s REAL,
  UNIQUE(session_id, car));
"""


def build(pdf_root: Path, db_path: Path, year: int) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    season_dir = pdf_root / str(year)
    n_laps = 0
    for ev_dir in sorted(season_dir.iterdir()):
        if not ev_dir.is_dir():
            continue
        docs: dict[tuple, Path] = {}
        for pdf in ev_dir.glob("*.pdf"):
            m = FN_RE.match(pdf.name)
            if m:
                docs[(m["sess"], m["doc"])] = pdf
        # free practice: every lap of every car from the laptimes doc
        fp = next((p for (s, d), p in docs.items()
                   if s == "p0" and d.endswith("laptimes")), None)
        if fp is not None:
            m = FN_RE.match(fp.name)
            con.execute(
                "INSERT OR IGNORE INTO sessions(year,event,round,country,session_code,session_name)"
                " VALUES(?,?,?,?,?,?)",
                (year, ev_dir.name, int(m["rnd"]), m["country"], "p0", "Practice"))
            sid = con.execute(
                "SELECT id FROM sessions WHERE year=? AND event=? AND session_code='p0'",
                (year, ev_dir.name)).fetchone()[0]
            fp_rows = parse_session_laptimes(fp)
            con.executemany(
                "INSERT OR REPLACE INTO laps VALUES(?,?,?,?,?,?,?,?)",
                [(sid, r["car"], r["lap"], None, None, None, r["laptime_s"],
                  1 if r["pit"] else 0) for r in fp_rows])
            for r in fp_rows:
                con.execute("INSERT OR IGNORE INTO drivers VALUES(?,?,?,?)",
                            (sid, r["car"], r["driver"], ""))
            for doc_name, parser, sql in (
                ("sectoranalysis", parse_sector_analysis,
                 "INSERT OR REPLACE INTO sectors VALUES(?,?,?,?,?,?,?,?,?,?)"),
            ):
                d = next((p for (s, dd), p in docs.items()
                          if s == "p0" and dd.endswith(doc_name)), None)
                if d:
                    for r in parser(d):
                        con.execute(sql, (sid, r["car"], r["lap"], r["s1"], r["s2"],
                                          r["s3"], r["v1"], r["v2"], r["v3"],
                                          r["laptime_s"]))
            spd0 = next((p for (s, dd), p in docs.items()
                         if s == "p0" and dd.endswith("maximumspeeds")), None)
            if spd0:
                for r in parse_max_speeds(spd0):
                    con.execute("INSERT OR REPLACE INTO speeds VALUES(?,?,?,?)",
                                (sid, r["car"], r["trap"], r["kmh"]))
            print(f"[db] {ev_dir.name} Practice: {len(fp_rows)} lap rows")

        for sess in ("r1", "r2"):
            hist = next((p for (s, d), p in docs.items()
                         if s == sess and d.endswith("historychart")), None)
            if hist is None:
                continue
            m = FN_RE.match(hist.name)
            cur = con.execute(
                "INSERT OR IGNORE INTO sessions(year,event,round,country,session_code,session_name)"
                " VALUES(?,?,?,?,?,?)",
                (year, ev_dir.name, int(m["rnd"]), m["country"], sess, SESSION_NAMES[sess]))
            sid = con.execute(
                "SELECT id FROM sessions WHERE year=? AND event=? AND session_code=?",
                (year, ev_dir.name, sess)).fetchone()[0]

            rows = parse_history_chart(hist)
            con.executemany(
                "INSERT OR REPLACE INTO laps VALUES(?,?,?,?,?,?,?,?)",
                [(sid, r["car"], r["lap"], r["pos"], r["gap_s"], r["gap_text"],
                  r["laptime_s"], 1 if r["gap_text"] == "PIT" else 0) for r in rows])
            n_laps += len(rows)

            pits = next((p for (s, d), p in docs.items()
                         if s == sess and d.endswith("pitstopsummary")), None)
            if pits:
                for r in parse_pitstop_summary(pits):
                    con.execute(
                        "INSERT OR REPLACE INTO pitstops VALUES(?,?,?,?,?,?)",
                        (sid, r["car"], r["lap"], r["stop"], r["duration_s"], r["tod"]))
                    con.execute(
                        "INSERT OR IGNORE INTO drivers VALUES(?,?,?,?)",
                        (sid, r["car"], r["driver"], r["team"]))
            else:
                # some packs ship without a pitstopsummary (e.g. Melbourne 2026)
                # — synthesize stops from the history chart's PIT flags so the
                # stint structure survives (duration unknown)
                for i, (car, lap) in enumerate(con.execute(
                        "SELECT car, lap FROM laps WHERE session_id=? AND pit=1 "
                        "ORDER BY car, lap", (sid,)).fetchall()):
                    stop_n = con.execute(
                        "SELECT COUNT(*)+1 FROM pitstops WHERE session_id=? AND car=?",
                        (sid, car)).fetchone()[0]
                    con.execute("INSERT OR IGNORE INTO pitstops VALUES(?,?,?,?,?,?)",
                                (sid, car, lap, stop_n, None, None))

            sect = next((p for (s, d), p in docs.items()
                         if s == sess and d.endswith("sectoranalysis")), None)
            if sect:
                for r in parse_sector_analysis(sect):
                    con.execute(
                        "INSERT OR REPLACE INTO sectors VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (sid, r["car"], r["lap"], r["s1"], r["s2"], r["s3"],
                         r["v1"], r["v2"], r["v3"], r["laptime_s"]))

            spd = next((p for (s, d), p in docs.items()
                        if s == sess and d.endswith("maximumspeeds")), None)
            if spd:
                for r in parse_max_speeds(spd):
                    con.execute("INSERT OR REPLACE INTO speeds VALUES(?,?,?,?)",
                                (sid, r["car"], r["trap"], r["kmh"]))

            if sess == "r2":
                # grid for the feature = qualifying classification
                q = next((p for (s, d), p in docs.items()
                          if s == "q0" and "classification" in d), None)
                if q:
                    for r in parse_quali_classification(q):
                        con.execute("INSERT OR REPLACE INTO grid VALUES(?,?,?,?)",
                                    (sid, r["car"], r["pos"], r["best_s"]))

            cls = next((p for (s, d), p in docs.items()
                        if s == sess and "classification" in d), None)
            if cls:
                for r in parse_classification(cls):
                    con.execute("INSERT OR IGNORE INTO drivers VALUES(?,?,?,?)",
                                (sid, r["car"], r["driver"], r["team"]))
            print(f"[db] {ev_dir.name} {SESSION_NAMES[sess]}: "
                  f"{len(rows)} lap rows")
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM laps").fetchone()[0]
    sess_n = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    print(f"[db] {db_path}: {sess_n} sessions, {total} lap rows (+{n_laps} this run)")
    con.close()


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="f2strat build-db")
    p.add_argument("--year", type=int, default=2025)
    p.add_argument("--pdfs", type=Path, default=Path("data/pdfs"))
    p.add_argument("--db", type=Path, default=Path("data/f2.sqlite"))
    args = p.parse_args(argv)
    build(args.pdfs, args.db, args.year)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
