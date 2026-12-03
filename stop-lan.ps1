$ErrorActionPreference = 'Stop'
$statePath = Join-Path $PSScriptRoot '.lan\server.json'
if (-not (Test-Path -LiteralPath $statePath)) { Write-Host 'No LAN service state found.'; exit }
$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
$process = Get-CimInstance Win32_Process -Filter "ProcessId = $($state.pid)"
if ($process) {
  if (-not $process.CommandLine.Contains('app.lan:app') -or -not $process.CommandLine.Contains($PSScriptRoot)) {
    throw 'Process identity has changed. Refusing to stop an unrelated process.'
  }
  & taskkill.exe /PID $state.pid /T /F
  if ($LASTEXITCODE -ne 0) { throw 'Could not stop the LAN service.' }
}
Remove-Item -LiteralPath $statePath
Write-Host 'LAN service stopped.'
