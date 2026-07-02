# f2strat — live race strategy toolkit for FIA Formula 2

Pit-wall tooling for F2: live-timing recorder, historical lap database, tyre-deg /
pit-loss fitting, and a lap-wise strategy simulator. See `PLAN.md` for the full
investigation & roadmap, `docs/livetiming-schema.md` for the feed schema.

## Setup

```
pip install websockets requests pymupdf numpy
```

## Commands

```
python -m f2strat record --series F2 [--probe]   # record the live SignalR feed (F3 too)
python -m f2strat fetch-pdfs --year 2025          # download FIA event timing PDFs
python -m f2strat build-db --year 2025            # parse PDFs -> data/f2.sqlite
python -m f2strat fit --all                       # deg + pit-loss table, whole season
python -m f2strat fit --event yas-marina --session r2   # full JSON for one race
python -m f2strat sim --validate                  # sim optimum vs actual 2025 stops
python -m f2strat sim --laps 33 --base 100 --pitloss 33 --deg-prime .10 --deg-option .13
```

## State (2026-07-02)

- **Phase 0 done**: recorder live-verified against `ltss.fiaformula2.com/streaming`
  (public unauthenticated SignalR; hub `Streaming` only). The `GetData2` snapshot
  persists between sessions — schema documented. Run the recorder during the next
  round to capture live `datafeed` delta frames (the remaining unknown).
- **Phase 1 done**: 2025 season DB (13/14 rounds published, 23 race sessions,
  12,679 laps, fastest-lap cross-check 364/378 exact — the rest are deleted-lap
  artefacts + 1 genuine source discrepancy). Season fits: fuel ≈ **-0.09 s/lap**,
  deg medians Sakhir 0.28 / Monza 0.25 / Barcelona 0.14 / Spielberg 0.14 /
  Yas 0.12 s/lap; green-flag pit loss 30-46 s per track. Validation verdicts:
  OK (Sakhir, Spa — model matches winners' stops), EARLY (Imola, Spielberg, Yas —
  the real undercut rush at the window opening; free-track optimum is only worth
  ~5 s so track position dominates), SC (Monaco, Silverstone, Monza — cheap-stop
  regime), skipped (4 races where every stop happened under SC).
- **Next (Phase 2/3)**: live normalizer + gap board off recorded frames;
  pairwise undercut simulation + SC pit-now advisor (the EARLY/SC verdicts above
  are precisely the two competitive effects the live tool must add on top of the
  free-track optimizer).

## Key F2 rules encoded (2025+2026 sporting regs, verified)

Feature race: 1 mandatory stop, ≥2 wheels, not before 6 laps completed, **not
under VSC (a VSC stop does not count)**, both dry compounds. **Pits open under
full SC** → SC = the dominant cheap-stop lever. 5 dry sets (3 prime + 2 option)
+ 3 wet per weekend; **no tyre warmers**; no refuelling; 60 km/h pit lane.
Sprint: reverse-top-10 grid, no mandatory stop.

Data source ToS: FIA/F2 content is personal-non-commercial — keep this tool private.
