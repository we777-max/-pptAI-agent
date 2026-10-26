$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root 'backend'
$web = Join-Path $root 'web'
# 优先使用已装好依赖的 .venv311（项目要求 Python >= 3.11，系统默认版本可能不满足）。
$venvPython = Join-Path $backend '.venv311\Scripts\python.exe'

if (-not (Test-Path $venvPython)) {
  Write-Host '首次运行：创建后端虚拟环境（.venv311）...' -ForegroundColor Cyan
  py -3.11 -m venv (Join-Path $backend '.venv311')
  & $venvPython -m pip install -e "$backend[dev]"
}

if (-not (Test-Path (Join-Path $web 'node_modules'))) {
  Write-Host '首次运行：安装前端依赖...' -ForegroundColor Cyan
  Push-Location $web
  npm install
  Pop-Location
}

# 启动 PPTAgent 高保真 Sidecar（需要 Docker Desktop 在运行；跳过也不影响使用，自动回退内置布局）
Write-Host '启动高保真渲染服务（PPTAgent Sidecar）...' -ForegroundColor Cyan
docker compose -f (Join-Path $root 'docker-compose.pptagent.yml') up -d 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Host 'Docker 未运行，已跳过高保真渲染（生成时使用内置布局）。' -ForegroundColor Yellow
}

Write-Host '启动后端：http://127.0.0.1:8010' -ForegroundColor Green
Start-Process powershell.exe -WorkingDirectory $backend -ArgumentList @(
  '-NoExit', '-Command',
  "& '$venvPython' -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8010"
)

Write-Host '启动前端：http://localhost:3000' -ForegroundColor Green
Start-Process powershell.exe -WorkingDirectory $web -ArgumentList @(
  '-NoExit', '-Command',
  'npm run dev'
)

Start-Sleep -Seconds 2
Start-Process 'http://localhost:3000'
Write-Host '前后端已启动，浏览器正在打开。' -ForegroundColor Green
