"""Parsers for FIA F2 timing PDFs (text-layer based, PyMuPDF).

Layouts verified against 2025 Yas Marina Feature Race PDFs:

history chart  — repeated blocks:  "LAP n" "GAP" "TIME" then per classified car
                 (in running order): car_no [gap] laptime.  The leader has NO gap
                 token; gap may be "PIT" (in-lap/out-lap), "n LAP(S)" for lapped
                 cars, or a decimal.  Lap times are m:ss.mmm.
pit stop summary — header NO/DRIVER/TEAM/LAP/TIME OF DAY/STOP/DURATION/TOTAL TIME,
                 then rows of 8 fields, each field on its own text line.
                 DURATION is pit-lane transit time (entry->exit), not standstill.
classification  — header then rows: pos, car_no, driver, [*], team, laps, time,
                 gap, int, km/h, fastest, on, pts (leader lacks gap/int; some
                 rows lack fastest/pts) — used for car_no -> driver/team mapping.

The sector-analysis PDF uses a multi-column layout whose driver headers are not
in the text flow; not parsed in v1 (history chart covers lap times).
"""

from __future__ import annotations

import re
from pathlib import Path

import fitz

TIME_RE = re.compile(r"^\d+:\d\d\.\d{3}$")           # 1:41.386
LONGTIME_RE = re.compile(r"^\d+:\d\d:\d\d(\.\d+)?$")  # 1:01:24.429 / 13:20:08
GAP_RE = re.compile(r"^\d+\.\d{1,3}$")               # 5.505
INT_RE = re.compile(r"^\d{1,3}$")


def _t2s(t: str) -> float:
    """'1:41.386' or '1:01:24.429' -> seconds."""
    parts = t.split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def _tokens(pdf: Path, split_ws: bool = False) -> list[str]:
    """Text-layer tokens. split_ws=True splits lines on whitespace too — needed
    for numeric grids (history chart) where the text layer sometimes merges two
    cells into one line ('102.222 1:44.400'); kept off for documents with
    multi-word name/team fields."""
    doc = fitz.open(pdf)
    toks: list[str] = []
    for page in doc:
        for raw in page.get_text().split("\n"):
            s = raw.strip()
            if not s:
                continue
            if split_ws:
                toks.extend(s.split())
            else:
                toks.append(s)
    doc.close()
    return toks


# --------------------------------------------------------------------------- #
# history chart
# --------------------------------------------------------------------------- #

def parse_history_chart(pdf: Path) -> list[dict]:
    """-> [{lap, pos, car, gap_s, gap_text, laptime_s}] in running order per lap."""
    toks = _tokens(pdf, split_ws=True)
    rows: list[dict] = []
    lap = None
    pos = 0
    i = 0
    n = len(toks)
    while i < n:
        tok = toks[i]
        # whitespace-split tokens: a block header is always "LAP n GAP TIME",
        # which distinguishes it from a lapped-car gap ("n LAP"/"n LAPS")
        if tok == "LAP" and i + 2 < n and INT_RE.match(toks[i + 1]) \
                and toks[i + 2] == "GAP":
            lap = int(toks[i + 1])
            pos = 0
            i += 2
            continue
        if lap is None or tok in ("GAP", "TIME"):
            i += 1
            continue
        if INT_RE.match(tok):
            # lapped-gap lookahead: "1" "LAP"/"LAPS" belongs to the PREVIOUS row
            if i + 1 < n and toks[i + 1] in ("LAP", "LAPS") and rows and rows[-1]["lap"] == lap:
                # mis-split: this is a gap for a row already emitted? cannot happen
                # in practice because gap precedes laptime; guard anyway
                i += 2
                continue
            car = tok
            gap_text, gap_s, laptime_s = None, None, None
            j = i + 1
            # collect up to the next car number
            while j < n and not INT_RE.match(toks[j]) and not toks[j].startswith("LAP "):
                t = toks[j]
                if TIME_RE.match(t) or LONGTIME_RE.match(t):
                    laptime_s = _t2s(t)
                    j += 1
                    break
                gap_text = t if gap_text is None else f"{gap_text} {t}"
                j += 1
            # "1 LAP" gap: car_no, "1", "LAP", laptime
            if laptime_s is None and j < n and INT_RE.match(toks[j]) and j + 1 < n \
                    and toks[j + 1] in ("LAP", "LAPS"):
                gap_text = f"{toks[j]} {toks[j+1]}"
                j += 2
                if j < n and (TIME_RE.match(toks[j]) or LONGTIME_RE.match(toks[j])):
                    laptime_s = _t2s(toks[j])
                    j += 1
            if laptime_s is not None:
                pos += 1
                if gap_text and GAP_RE.match(gap_text):
                    gap_s = float(gap_text)
                rows.append({"lap": lap, "pos": pos, "car": int(car),
                             "gap_s": gap_s, "gap_text": gap_text,
                             "laptime_s": laptime_s})
                i = j
                continue
        i += 1
    return rows


# --------------------------------------------------------------------------- #
# pit stop summary
# --------------------------------------------------------------------------- #

def parse_pitstop_summary(pdf: Path) -> list[dict]:
    """-> [{car, driver, team, lap, tod, stop, duration_s, total_s}]."""
    toks = _tokens(pdf)
    rows: list[dict] = []
    # drop everything before the header block
    try:
        start = toks.index("TOTAL TIME") + 1
    except ValueError:
        return rows
    i = start
    n = len(toks)
    while i + 7 < n:
        if not INT_RE.match(toks[i]):
            i += 1
            continue
        car, driver, team = toks[i], toks[i + 1], toks[i + 2]
        # team may spill over multiple lines until an int (LAP)
        j = i + 3
        while j < n and not INT_RE.match(toks[j]):
            team += " " + toks[j]
            j += 1
        if j + 4 >= n:
            break
        lap, tod, stop, dur, tot = toks[j], toks[j + 1], toks[j + 2], toks[j + 3], toks[j + 4]
        if not (INT_RE.match(lap) and re.match(r"^\d+:\d\d:\d\d$", tod)
                and INT_RE.match(stop)):
            i += 1
            continue
        try:
            rows.append({
                "car": int(car), "driver": driver, "team": team,
                "lap": int(lap), "tod": tod, "stop": int(stop),
                "duration_s": _t2s(dur) if ":" in dur else float(dur),
                "total_s": _t2s(tot) if ":" in tot else float(tot),
            })
        except ValueError:
            i += 1
            continue
        i = j + 5
    return rows


# --------------------------------------------------------------------------- #
# race classification (entry mapping + fastest laps)
# --------------------------------------------------------------------------- #

# driver names print as "First SURNAME", optionally starred ("Alexander DUNNE *")
# --------------------------------------------------------------------------- #
# practice / qualifying lap times (every lap of every car)
# --------------------------------------------------------------------------- #

_LAPNO_RE = re.compile(r"^(\d+)\s*(P?)\s*$")
_FP_HDR_RE = re.compile(r"^(\d+)\s+(\S.*[A-Z]{2,}.*)$")


def parse_session_laptimes(pdf: Path) -> list[dict]:
    """practicesession/qualifyingsession laptimes -> [{car, driver, lap,
    laptime_s|None, pit}]. Lap 1 prints the TIME OF DAY (no lap time); 'P'
    marks pit in-laps; column order within a driver block is irrelevant."""
    rows: list[dict] = []
    car = driver = None
    pending = None
    for tok in _tokens(pdf):
        if tok in ("NO", "TIME"):
            pending = None
            continue
        m = _FP_HDR_RE.match(tok)
        if m and not _LAPNO_RE.match(tok) and any(
                w.isupper() and len(w) >= 2 for w in m.group(2).split()):
            car, driver = int(m.group(1)), m.group(2).strip()
            pending = None
            continue
        lm = _LAPNO_RE.match(tok)
        if lm and car is not None:
            pending = (int(lm.group(1)), lm.group(2) == "P")
            continue
        if pending and car is not None:
            lap, pit = pending
            pending = None
            t = None
            if TIME_RE.match(tok):
                t = _t2s(tok)
            elif re.match(r"^\d+:\d\d\.\d{3}$", tok):
                t = _t2s(tok)
            rows.append({"car": car, "driver": driver, "lap": lap,
                         "laptime_s": t, "pit": pit})
    return rows


# --------------------------------------------------------------------------- #
# maximum speeds (per-trap session maxima: ST / FL / I1 / I2)
# --------------------------------------------------------------------------- #

_TRAPS = {"SPEED TRAP": "ST", "FINISH LINE": "FL",
          "INTERMEDIATE 1": "I1", "INTERMEDIATE 2": "I2"}
_CARNAME_RE = re.compile(r"^(\d+)\s+([A-Z]\..+)$")
_SPEED_RE = re.compile(r"^\d{2,3}\.\d$")


def parse_max_speeds(pdf: Path) -> list[dict]:
    """-> [{trap: 'ST'|'FL'|'I1'|'I2', car, driver, kmh}] session maxima."""
    rows: list[dict] = []
    trap = None
    pending = None
    for tok in _tokens(pdf):
        if tok in _TRAPS:
            trap = _TRAPS[tok]
            pending = None
            continue
        if tok == "KM/H" or trap is None:
            continue
        m = _CARNAME_RE.match(tok)
        if m:
            pending = (int(m.group(1)), m.group(2))
            continue
        if pending and _SPEED_RE.match(tok):
            rows.append({"trap": trap, "car": pending[0],
                         "driver": pending[1], "kmh": float(tok)})
            pending = None
    return rows


# --------------------------------------------------------------------------- #
# qualifying classification (grid + best time)
# --------------------------------------------------------------------------- #

def _is_quali_name(tok: str) -> bool:
    # "Noel LEON" or initial-style "T. INTHRAPHUVASAK"
    if tok in ("LAP", "LAPS", "DNF", "DNS", "DSQ", "PIT", "GAP", "TIME"):
        return False
    return bool(re.match(r"^(?:[A-Z]\.|[A-Z][a-z'\-\.]+)(?: [A-Za-z'\-\.]+)* [A-Z'\-]{2,}\s*\*?$", tok))


def parse_quali_classification(pdf: Path) -> list[dict]:
    """-> [{pos, car, driver, team, best_s}] in grid order."""
    toks = _tokens(pdf)
    rows: list[dict] = []
    i, n = 0, len(toks)
    while i + 3 < n:
        if toks[i] in ("NOT CLASSIFIED", "PENALTIES"):
            break
        if INT_RE.match(toks[i]) and INT_RE.match(toks[i + 1]) \
                and _is_quali_name(toks[i + 2]):
            pos, car, driver = int(toks[i]), int(toks[i + 1]), toks[i + 2]
            j = i + 3
            team_parts = []
            while j < n and not TIME_RE.match(toks[j]) and len(team_parts) < 5:
                team_parts.append(toks[j])
                j += 1
            best = _t2s(toks[j]) if j < n and TIME_RE.match(toks[j]) else None
            rows.append({"pos": pos, "car": car,
                         "driver": driver.strip("* "),
                         "team": " ".join(team_parts), "best_s": best})
            i = j + 1
            continue
        i += 1
    return rows


# --------------------------------------------------------------------------- #
# sector analysis (multi-column layout -> word geometry, not text flow)
# --------------------------------------------------------------------------- #

def parse_sector_analysis(pdf: Path) -> list[dict]:
    """-> [{car, driver, lap, s1,s2,s3, v1,v2,v3, laptime_s}].

    Layout (verified 2025+2026): one driver per page, header "<car> First SURNAME";
    two half-columns of rows; each half has its own header line
    "LAP TIME KM/H TIME KM/H TIME KM/H TIME" whose word x-positions anchor the
    8 data columns. Lap 1 has no S1 time and prints TIME OF DAY instead of the
    lap time. KM/H columns are the sector-end speed traps.
    """
    doc = fitz.open(pdf)
    rows: list[dict] = []
    hdr_name = re.compile(r"^[A-Z][A-Za-z'\-]+$")

    for page in doc:
        words = page.get_text("words")
        # --- driver header(s): INT then FirstName... then SURNAME on one line
        headers = []
        by_line: dict[int, list] = {}
        for w in words:
            by_line.setdefault(round(w[1] / 4), []).append(w)
        for line in by_line.values():
            line = sorted(line, key=lambda w: w[0])
            # a line may hold TWO headers (2025 docs: two drivers side by side);
            # each header = digit word + name words up to the next digit word
            i = 0
            while i < len(line) - 2:
                if line[i][4].isdigit() and hdr_name.match(line[i + 1][4]):
                    j = i + 1
                    name_words = []
                    while j < len(line) and not line[j][4].isdigit():
                        name_words.append(line[j][4])
                        j += 1
                    if len(name_words) >= 2 and any(
                            t.isupper() and len(t) >= 2 for t in name_words):
                        headers.append((line[i][1], line[i][0],
                                        int(line[i][4]), " ".join(name_words)))
                        i = j
                        continue
                i += 1
        if not headers:
            continue
        headers.sort()

        # --- half-column anchors: each 'LAP' header word + its TIME/KM/H row.
        # A LAP column belongs to the RIGHTMOST header left of it in the band
        # above (handles both one-driver-two-halves and two-drivers-per-page).
        lap_hdrs = sorted([w for w in words if w[4] == "LAP"], key=lambda w: (w[1], w[0]))
        for lh in lap_hdrs:
            cands = [(x_h, y_h, car, name) for (y_h, x_h, car, name) in headers
                     if y_h < lh[1] < y_h + 60 and x_h <= lh[0] + 20]
            if not cands:
                continue
            x_h, y_h, car, name = max(cands)
            y_end = min((y2 for (y2, _, _, _) in headers if y2 > y_h + 10),
                        default=1e9)
            if True:
                # column anchors: header words right of this LAP on the same line
                same = sorted([w for w in words
                               if abs(w[1] - lh[1]) < 3 and w[0] >= lh[0]],
                              key=lambda w: w[0])
                anchors = [w[0] + (w[2] - w[0]) / 2 for w in same[:8]]
                if len(anchors) < 8:
                    continue
                x_lo, x_hi = lh[0] - 12, anchors[-1] + 30
                # data rows below the header, within this half, above next block
                data: dict[int, dict[int, str]] = {}
                for w in words:
                    if not (lh[1] + 5 < w[1] < y_end - 10):
                        continue
                    if not (x_lo <= w[0] < x_hi):
                        continue
                    ci = min(range(8), key=lambda i: abs(
                        (w[0] + (w[2] - w[0]) / 2) - anchors[i]))
                    data.setdefault(round(w[1]), {})[ci] = w[4]
                for y in sorted(data):
                    r = data[y]
                    if 0 not in r or not r[0].isdigit():
                        continue
                    lap = int(r[0])

                    def sec(i):
                        v = r.get(i)
                        try:
                            return float(v) if v and ":" not in v else None
                        except ValueError:
                            return None

                    lt = r.get(7)
                    laptime = _t2s(lt) if lt and TIME_RE.match(lt) else None
                    rows.append({"car": car, "driver": name, "lap": lap,
                                 "s1": sec(1), "v1": sec(2), "s2": sec(3),
                                 "v2": sec(4), "s3": sec(5), "v3": sec(6),
                                 "laptime_s": laptime})
    doc.close()
    return rows


_NAME_RE = re.compile(r"^(?=.*\b[A-Z]{2,}\b)(?=.*[a-z])[A-Za-z'\-\. *]+$")
_SECTION_STOPS = ("NOT CLASSIFIED", "FASTEST LAP", "POLE POSITION",
                  "PENALTIES", "OVERALL FASTEST LAP")
_NOT_NAMES = {"LAP", "LAPS", "DNF", "DNS", "DSQ", "PIT", "GAP", "TIME"}


def _is_name(tok: str) -> bool:
    return tok not in _NOT_NAMES and bool(_NAME_RE.match(tok))


def parse_classification(pdf: Path) -> list[dict]:
    """-> [{pos|None, car, driver, team, laps, fastest_s|None, fastest_on|None}].

    Classified rows anchor on (pos INT, car INT, "First SURNAME"); the
    NOT CLASSIFIED section's rows lack the position column and anchor on
    (car INT, name). Row field scan stops at either anchor shape or a section
    header, so a row can never steal the next row's fastest lap. The fastest
    lap is the LAST m:ss.mmm token immediately followed by an integer (the
    "ON" column) — the race TOTAL time of sub-hour races also looks like
    m:ss.mmm, but it precedes gap/speed fields, never an integer.
    """
    toks = _tokens(pdf)
    rows: list[dict] = []
    i, n = 0, len(toks)
    classified = True

    def anchor_at(k: int) -> int:
        """0 = no anchor; 2 = (pos,car,name); 1 = (car,name) unclassified."""
        if k + 2 < n and INT_RE.match(toks[k]) and INT_RE.match(toks[k + 1]) \
                and _is_name(toks[k + 2]):
            return 2
        if not classified and k + 1 < n and INT_RE.match(toks[k]) \
                and _is_name(toks[k + 1]):
            return 1
        return 0

    while i < n:
        if toks[i] in _SECTION_STOPS:
            if toks[i] == "NOT CLASSIFIED":
                classified = False
            elif toks[i] in ("FASTEST LAP", "POLE POSITION", "OVERALL FASTEST LAP",
                             "PENALTIES"):
                break  # trailer sections — no more result rows
            i += 1
            continue
        kind = anchor_at(i)
        if not kind:
            i += 1
            continue
        if kind == 2:
            pos, car, driver = int(toks[i]), int(toks[i + 1]), toks[i + 2]
            j = i + 3
        else:
            pos, car, driver = None, int(toks[i]), toks[i + 1]
            j = i + 2
        team_parts = []
        while j < n and not INT_RE.match(toks[j]) and toks[j] not in _SECTION_STOPS:
            team_parts.append(toks[j])
            j += 1
        if j >= n or toks[j] in _SECTION_STOPS:
            i = j
            continue
        laps = int(toks[j])
        j += 1
        fastest_s, fastest_on = None, None
        k = j
        while k < n and not anchor_at(k) and toks[k] not in _SECTION_STOPS:
            if TIME_RE.match(toks[k]) and k + 1 < n and INT_RE.match(toks[k + 1]):
                fastest_s = _t2s(toks[k])
                fastest_on = int(toks[k + 1])
            k += 1
        rows.append({"pos": pos, "car": car,
                     "driver": driver.replace(" *", "").strip("* "),
                     "team": " ".join(team_parts).replace("*", "").strip(),
                     "laps": laps, "fastest_s": fastest_s,
                     "fastest_on": fastest_on})
        i = k
    return rows
