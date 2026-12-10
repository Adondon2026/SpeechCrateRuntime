param([string]$Proxy = '')
$ErrorActionPreference = 'Stop'
$VcPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $VcPython)) {
    py -3.12 -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 venv creation failed.' }
}
$InstallArgs = @()
if ($Proxy) { $InstallArgs += @('--proxy', $Proxy) }
& $VcPython -X utf8 (Join-Path $PSScriptRoot 'install.py') @InstallArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
