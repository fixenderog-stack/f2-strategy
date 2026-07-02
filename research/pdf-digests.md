# Digests of the two provided PDFs (2026-07-02)

Full extracted text preserved in scratchpad (`endurance.txt`, `racelogic.txt` — session-temporary). Neither PDF contains core strategy math (pit-loss, deg curves, undercut formulas) — that comes from the course + TUM literature. What they contribute:

## Endurance-Racing-Guide-V1.1.pdf (Ross Bentley, 34 pp) — driver-facing, qualitative
Codifiable heuristics:
- **SC/FCY compresses all gaps to zero** (field packs up behind SC) — the single biggest strategy discontinuity to model.
- **Pit-under-SC rule of thumb: if ≥~50% through the stint window when FCY comes out, pit** (generalizes from fuel to tyre stints).
- Estimate SC duration live — it's an explicit strategy input.
- **In-lap/out-lap execution deltas are first-class quantities** (flat-out to pit entry; up-to-speed on cold tyres) — they are the driver-specific inputs of undercut math.
- Stint KPI = sum of lap times, not best lap (consistency).
- Traffic cost asymmetry; don't fight a car that's about to pit (anticipate rivals' stops ~1 lap ahead).
- Track grip evolves (rubbering-in) → pace models need session-evolution terms.
- Pit-exit rejoin logic differs under SC (held at pit-out until pack passes).

## Racelogic-ebook-advanced-circuit-driving.pdf (VBOX, 98 pp) — driving technique + data analysis
~85% cornering technique; the useful 15%:
- **Delta-T lap comparison must be aligned by GPS/track position, NOT distance/time** — distance alignment drifted 11.6 m ≈ 0.3 s error on a short track, >1 s on long ones (pp. 52-55). → align competitor laps by track position for micro-sector deltas.
- **Ideal lap = Σ best sectors**; auto-split sectors, colour session-best; pace-potential estimation for own car AND competitors (pp. 83-87).
- **Slipstream numbers** (p. 94-97): tow at 7-10 car lengths ≈ +3 mph / 0.2-0.25 s per straight, ~1.5-2 s/lap if every straight; too-close costs ~0.15 s in the next corner. → inputs for overtake/DRS-train vs undercut decisions.
- Tyre temp ↔ load causality + camber/pressure/bias diagnosis via IR temps (pp. 90-93) — background for temp terms in deg model.
- Wet pace is discoverable over 3-4 exploration laps (grip off-line) → model large lap-time scatter at rain onset.
- Time cost of distance = Δd/v — quick line/track-position arithmetic.
