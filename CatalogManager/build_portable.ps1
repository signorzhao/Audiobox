param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$distRoot = Join-Path $repo "dist"
$buildRoot = Join-Path $repo "build"
$portable = Join-Path $distRoot "AudioBoxCatalogManager"

foreach ($target in @($distRoot, $buildRoot)) {
    $resolvedParent = (Resolve-Path (Split-Path $target -Parent)).Path
    if (-not $target.StartsWith($resolvedParent, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Build target is outside the repository: $target"
    }
}

Push-Location $repo
try {
    & $Python -m unittest discover -s CatalogManager\tests -v
    if ($LASTEXITCODE -ne 0) { throw "Tests failed" }

    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --name AudioBoxCatalogManager `
        --onedir `
        --windowed `
        --distpath $distRoot `
        --workpath $buildRoot `
        --specpath $buildRoot `
        run_catalog_manager.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

    New-Item -ItemType Directory -Force -Path (Join-Path $portable "Incoming") | Out-Null
    Copy-Item -LiteralPath (Join-Path $repo "CatalogManager\PORTABLE_README.txt") `
        -Destination (Join-Path $portable "README.txt") -Force

    Write-Host "Portable build ready: $portable"
}
finally {
    Pop-Location
}
