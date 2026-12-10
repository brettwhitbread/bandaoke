$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$installer = Join-Path $root 'tesseract-ocr-w64-setup-5.5.3.20260724.exe'
$target = Join-Path $root 'tools\tesseract\5.5.3'
$exe = Join-Path $target 'tesseract.exe'
$data = Join-Path $target 'tessdata\eng.traineddata'
if (-not (Test-Path $installer)) { throw "Offline installer missing: $installer" }
if (-not (Test-Path $exe)) {
  New-Item -ItemType Directory -Force -Path $target | Out-Null
  Write-Host "Installing bundled Tesseract 5.5.3 offline into $target"
  # NSIS /D must be last and unquoted; Start-Process -ArgumentList joins with spaces.
  $proc = Start-Process -FilePath $installer -ArgumentList "/S /D=$target" -Wait -PassThru
  if ($proc.ExitCode -ne 0) { throw "Installer failed with exit code $($proc.ExitCode)" }
}
if (-not (Test-Path $exe)) { throw "Missing OCR executable: $exe" }
if (-not (Test-Path $data)) { throw "Missing English language model: $data" }
$env:TESSDATA_PREFIX = Join-Path $target 'tessdata'
& $exe --version
if ($LASTEXITCODE -ne 0) { throw 'Bundled Tesseract failed to start.' }
Write-Host 'Bundled Tesseract 5.5.3 is ready; no download or PATH changes required.' -ForegroundColor Green
