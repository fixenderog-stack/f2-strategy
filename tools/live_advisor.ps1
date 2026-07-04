# One-shot: live pit-wall advisor for the Silverstone feature (Sun 2026-07-05).
$root = "C:\Users\gaspa\f2-strategy"
Set-Location $root
New-Item -ItemType Directory -Force -Path "$root\logs" | Out-Null
python -m f2strat live --minutes 110 *>> "$root\logs\live_advisor.log"
