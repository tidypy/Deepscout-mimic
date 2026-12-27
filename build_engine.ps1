param(
    [ValidateSet("baseline", "patched")]
    [string]$Target = "baseline",
    [string]$Arch = "x86-64-bmi2"
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$ToolkitBin = Join-Path $RepoRoot "tools\w64devkit\bin"
$StockfishDir = Join-Path $RepoRoot "Stockfish"
$StockfishSrc = Join-Path $StockfishDir "src"
$EnginesDir = Join-Path $RepoRoot "engines"

if (-not (Test-Path (Join-Path $ToolkitBin "g++.exe"))) {
    throw "Portable w64devkit not found at $ToolkitBin"
}

$env:PATH = "$ToolkitBin;$env:PATH"
New-Item -ItemType Directory -Force -Path $EnginesDir | Out-Null

$OutExe = if ($Target -eq "baseline") {
    Join-Path $EnginesDir "sf_classical_base.exe"
} else {
    Join-Path $EnginesDir "sf_classical_mimic.exe"
}
$BenchOut = if ($Target -eq "baseline") {
    Join-Path $RepoRoot "bench_base.txt"
} else {
    Join-Path $RepoRoot "bench_patched.txt"
}

if ($Target -eq "patched") {
    $git = "C:\Program Files\Git\cmd\git.exe"
    if (-not (Test-Path $git)) { $git = "git" }
    & $git -C $StockfishDir apply --check (Join-Path $RepoRoot "patches\sf_classical_weights.patch")
    if ($LASTEXITCODE -ne 0) {
        throw "Patch check failed. Ensure Stockfish/ is clean before running -Target patched."
    }
    & $git -C $StockfishDir apply (Join-Path $RepoRoot "patches\sf_classical_weights.patch")
}

Push-Location $StockfishSrc
try {
    make clean | Out-Null
    make -j build ARCH=$Arch COMP=mingw
    if ($LASTEXITCODE -ne 0) {
        throw "Stockfish build failed for target '$Target' (exit $LASTEXITCODE)"
    }
    Copy-Item -Force "stockfish.exe" $OutExe
} finally {
    Pop-Location
}

Write-Host "Built $OutExe"
Write-Host "Running bench -> $BenchOut"
& $OutExe bench 2>&1 | Tee-Object -FilePath $BenchOut | Select-Object -Last 6
