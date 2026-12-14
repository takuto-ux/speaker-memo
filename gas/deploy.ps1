# Apps Script を更新する: gas/Code.gs と index.html を push し、ページがつないでいるデプロイを新バージョンにする（URLは変わらない）
# 事前に一度だけ:  npm i -g @google/clasp  →  clasp login
# 使い方:  powershell -ExecutionPolicy Bypass -File gas\deploy.ps1
$ErrorActionPreference = 'Stop'
$gas = $PSScriptRoot
$root = Split-Path $gas -Parent
$b = Join-Path $env:TEMP 'speaker-memo-gas'
if (Test-Path $b) { Remove-Item $b -Recurse -Force }
New-Item -ItemType Directory $b | Out-Null
Copy-Item (Join-Path $gas 'Code.gs'), (Join-Path $gas 'appsscript.json'), (Join-Path $gas '.clasp.json'), (Join-Path $root 'index.html') $b

# index.html の API_URL から、つなぎ先のデプロイIDを読む
$m = Select-String -Path (Join-Path $root 'index.html') -Pattern 'macros/s/([\w-]+)/exec'
if (-not $m) { throw 'index.html に Apps Script のURLが見つかりません' }
$dep = $m.Matches[0].Groups[1].Value

Push-Location $b
try {
  clasp push --force
  if ($LASTEXITCODE) { throw 'clasp push に失敗しました' }
  clasp create-deployment -i $dep -d ("update " + (Get-Date -Format 'yyyy-MM-dd HH:mm'))
  if ($LASTEXITCODE) { throw 'デプロイの更新に失敗しました' }
} finally { Pop-Location }
Write-Host "更新しました（デプロイ $($dep.Substring(0,12))… / URLはそのまま）"
