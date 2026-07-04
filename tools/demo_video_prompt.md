# Job: build the Campos demo video of today's F2 feature race (one-shot, autonomous)

You are running after the Silverstone F2 feature race (Sun 2026-07-05, raced 12:15).
Goal: a clean product-demo MP4 the founder can show to **Campos Racing**, showing the
f2strat tool working on TODAY'S real race. Work in `C:\Users\gaspa\f2-strategy`.
Read the memory topic `project_f2_strategy_tool_2026_07_02` first for full context.

## Material (should already exist — verify each)
- Today's live recording: newest `data\recordings\F2_*.jsonl` (feature frames)
- Live advisor output: `logs\live_advisor.log` + archived pages `logs\live_pages\lap_*.html`
- The plan as pre-registered: `SUNDAY_PLAN.md` / `site\plan-silverstone.pdf`
- If auto_update already ingested the race docs: `site\2026-silverstone.html`
  (the REAL race replay page with the Campos pit-wall panel). If not yet:
  run `powershell -File tools\auto_update.ps1` and check again; if FIA still
  hasn't published, build the replay page from the live recording instead
  (f2strat.live_advisor's LiveLoop reconstructs laps/stops; or wait/retry).

## Video structure (product-demo style, silent, 1280x720+, ~60-90s total)
1. Title card (dark #0d0d0d, white text): "f2strat — live race strategy · Campos Racing"
   + subtitle "F2 Silverstone feature · 5 July 2026 · fully automated" (3s)
2. Card: "Before the race — the plan" + 2-3s still of plan-silverstone (render the
   PDF page or the HTML to PNG) highlighting the recommendation line (4s)
3. Main sequence: the race replay page playing lap by lap with the CAMPOS PIT WALL
   panel visible — frame-per-half-lap PNGs assembled at ~8 fps (~35s)
4. Card: "Live calls during the race" + 3-4 stills of logs/live_pages snapshots (6s)
5. Results card: final result + one line "plan vs reality" (read the r2 report or
   reconstruct from the recording) (5s)
6. Outro card: "f2strat.vercel.app" (2s)

## Rendering frames (the reliable route — do NOT screen-record the desktop)
Per-lap screenshots via headless Chrome, one invocation per frame (bulletproof):
for each lap position, write a temp copy of the replay HTML that appends
`<script>pos=<LAP>;render(true);</script>` before </body>, then:
  "C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new
  --disable-gpu --window-size=1400,900 --screenshot=<frame.png> <file:///tmp.html>
(~2-4s per frame; 60-80 frames is fine). Title cards: write simple dark HTML,
same screenshot route. Assemble + concat with ffmpeg (installed):
  ffmpeg -framerate 8 -i f%03d.png ... ; concat demuxer for the card sections.
A CDP-websocket approach was tried and hung — prefer the one-shot screenshot loop.

## Output + wrap-up
- `C:\Users\gaspa\Downloads\f2strat_demo_silverstone.mp4` (primary deliverable)
- copy to `site\demo.mp4` + `cd site && vercel deploy --prod --yes`
- commit any code/scripts you added; append what you did to `logs\demo_video.log`
- guardrails: never touch `data\recordings\` destructively; do not record the
  desktop/screen (privacy incident yesterday); everything from files only.
