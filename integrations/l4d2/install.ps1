# Builds and installs the EMPATHY Director add-on. Close Left 4 Dead 2 first.
# Optional: -GameDir <left4dead2 folder>; otherwise the Steam library is searched.
param([string]$GameDir)
$ErrorActionPreference = "Stop"
$repo = Resolve-Path (Join-Path $PSScriptRoot "../..")
$py = Join-Path $repo ".venv/Scripts/python.exe"
$argv = @((Join-Path $PSScriptRoot "install.py"))
if ($GameDir) { $argv += $GameDir }
& $py @argv
if ($LASTEXITCODE) { exit $LASTEXITCODE }
