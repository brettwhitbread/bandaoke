# Run once from PowerShell. Copies an already-installed Tesseract into Bandaoke.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$source = Join-Path $env:ProgramFiles 'Tesseract-OCR'
$target = Join-Path $root 'tools\tesseract'
if (-not (Test-Path (Join-Path $source 'tesseract.exe'))) {
  Write-Host 'Tesseract is not installed at the standard Windows location.' -ForegroundColor Yellow
  Write-Host 'Install Tesseract once, then rerun this script to make Bandaoke portable.'
  exit 1
}
New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item -Path (Join-Path $source '*') -Destination $target -Recurse -Force
if (-not (Test-Path (Join-Path $target 'tessdata\eng.traineddata'))) {
  throw 'English OCR data is missing: tools\tesseract\tessdata\eng.traineddata'
}
& (Join-Path $target 'tesseract.exe') --version
Write-Host 'Bundled OCR is ready. The Bandaoke folder can now carry its own OCR files.' -ForegroundColor Green
