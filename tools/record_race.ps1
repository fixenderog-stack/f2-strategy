# One-shot: automatic race-day recording (Sun 2026-07-05, feature race).
# NO AI editing (founder instruction) — pure mechanical snapshot capture.
# See tools/snapshot_live.py for the method + why (screen/window video capture
# was tested tonight and rejected: unreliable, can grab the wrong window).
$root = "C:\Users\gaspa\f2-strategy"
Set-Location $root
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
python "$root\tools\snapshot_live.py" --minutes 120
python "$root\tools\snapshot_live.py" --assemble
