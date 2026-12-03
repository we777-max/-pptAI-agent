param(
  [ValidateRange(1024, 65535)][int]$Port = 3000,
  [switch]$SkipBuild
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$backend = Join-Path $root 'backend'
$web = Join-Path $root 'web'
$runtime = Join-Path $root '.lan'
$python = Join-Path $backend '.venv311\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
  throw 'Backend environment missing. Run start-dev.ps1 once to install dependencies.'
}
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
  throw "Port $Port is already in use. Stop the previous service or specify -Port 3008."
}
if (-not $SkipBuild) {
  $previousApiBase = $env:VITE_API_BASE_URL
  try {
    # A slash stays set on Windows and normalizes to the empty same-origin base.
    $env:VITE_API_BASE_URL = '/'
    Push-Location $web
    try {
      & npm.cmd run build
      if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    } finally { Pop-Location }
  } finally { $env:VITE_API_BASE_URL = $previousApiBase }
}
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
$arguments = @('-m', 'uvicorn', 'app.lan:app', '--app-dir', ('"{0}"' -f $backend),
  '--host', '0.0.0.0', '--port', $Port)
$process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $backend `
  -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtime 'server.log') `
  -RedirectStandardError (Join-Path $runtime 'server-error.log')
@{ pid = $process.Id; port = $Port; root = $root } | ConvertTo-Json | Set-Content (Join-Path $runtime 'server.json') -Encoding UTF8
$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
  Start-Sleep -Seconds 1
  try {
    $response = Invoke-RestMethod "http://127.0.0.1:$Port/healthz" -TimeoutSec 2
    if ($response.status -eq 'ok') { $ready = $true; break }
  } catch { }
  if ($process.HasExited) { break }
}
if (-not $ready) { throw "Service did not start. Check $runtime\server-error.log" }
Write-Host "LAN service ready. Local URL: http://localhost:$Port" -ForegroundColor Green
Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | ForEach-Object {
  foreach ($address in $_.IPv4Address) {
    Write-Host ("{0}: http://{1}:{2}" -f $_.InterfaceAlias, $address.IPAddress, $Port)
  }
}
Write-Host 'If other devices cannot connect, run deploy\allow-lan.ps1 as administrator.'
Write-Host 'Stop with stop-lan.ps1. Closing this terminal does not stop the service.'
