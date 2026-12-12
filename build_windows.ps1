# Media Compressor — Windows build script
# Run: powershell -ExecutionPolicy Bypass -File build_windows.ps1

Write-Host "=== Media Compressor Windows Build ===" -ForegroundColor Cyan

# 1. Check Python
python --version
if ($LASTEXITCODE -ne 0) {
    Write-Error "Python not found. Install Python 3.10+ from https://python.org"
    exit 1
}

# 2. Create venv if not exists
if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment..." -ForegroundColor Yellow
    python -m venv .venv
}

# 3. Activate venv (Windows)
$venv_python = ".venv\Scripts\python.exe"
$venv_pip = ".venv\Scripts\pip.exe"

# 4. Install dependencies
Write-Host "Installing dependencies..." -ForegroundColor Yellow
& $venv_pip install --upgrade pip
& $venv_pip install -r requirements.txt
& $venv_pip install pyinstaller

# 5. Check ffmpeg
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($null -eq $ffmpeg) {
    Write-Warning "ffmpeg not found in PATH. The app will prompt the user to install it at runtime."
} else {
    Write-Host "ffmpeg found: $($ffmpeg.Source)" -ForegroundColor Green
}

# 6. Build with PyInstaller
Write-Host "Building with PyInstaller..." -ForegroundColor Yellow
$iconArg = @()
if (Test-Path "icon.ico") {
    $iconArg = @("--icon", "icon.ico")
}
& $venv_python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onefile `
    --name "MediaCompressor" `
    --collect-submodules mc `
    $iconArg `
    main.py

if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
    exit 1
}

# 7. Done
Write-Host ""
Write-Host "=== Build complete ===" -ForegroundColor Green
Write-Host "Output: dist\MediaCompressor.exe" -ForegroundColor Cyan
Write-Host ""
Write-Host "NOTE: ffmpeg must be installed separately and in PATH." -ForegroundColor Yellow
Write-Host "Download: https://www.gyan.dev/ffmpeg/builds/" -ForegroundColor Yellow