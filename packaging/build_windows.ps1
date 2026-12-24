$ErrorActionPreference = "Stop"

param(
    [string]$Python = "python"
)

& $Python -m pip install -r old_project/requirements.txt pyinstaller
& $Python -m PyInstaller --clean --noconfirm packaging/AlarmReview.spec

$output = Join-Path (Get-Location) "dist/AlarmReview"
if (!(Test-Path (Join-Path $output "AlarmReview.exe"))) {
    throw "PyInstaller output is missing AlarmReview.exe"
}
if (!(Test-Path (Join-Path $output "config.example.yaml"))) {
    throw "PyInstaller output is missing config.example.yaml"
}
Write-Host "Built $output"
