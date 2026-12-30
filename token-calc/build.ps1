$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Python 3.14 or newer is required.' }
}
& $python -m pip install --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE) { throw 'Dependency installation failed.' }
& $python -m unittest -v
if ($LASTEXITCODE) { throw 'Tests failed.' }
New-Item -ItemType Directory -Force -Path build | Out-Null
& $python -c "from widgets import QApplication,icon; app=QApplication(['icon','-platform','offscreen']); assert icon().pixmap(128,128).save('build/app.ico','ICO')"
if ($LASTEXITCODE) { throw 'Icon generation failed.' }
$icon = Join-Path $PSScriptRoot 'build\app.ico'
& $python -m PyInstaller --log-level WARN --onefile --windowed --icon $icon --specpath build --name TokenCalc TokenCalc.py
if ($LASTEXITCODE) { throw 'Packaging failed.' }
