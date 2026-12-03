# 마켓데스크 배포: PC에서 검사 -> 서버 접속 1회로 백업·복사·빌드·재시작·확인(실패 시 자동 복원).
# 사용: powershell -File tools\deploy.ps1 [-Files public/app.js,worker.mjs] [-SkipTests]
param(
  [string[]]$Files = @("public/app.js", "public/app.css", "public/index.html", "worker.mjs", "markets.mjs", "additional-markets.mjs", "server-node.mjs", "auth.mjs", "public/order-flow.js", "public/raw-stock.js", "public/statement.js", "build.mjs"),
  [switch]$SkipTests
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$sshHost = "admin@61.111.38.122"
$key = "C:\Users\bluek\.ssh\designfile_new"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"

Write-Host "1/3 PC 검사"
foreach ($file in $Files) {
  if (-not (Test-Path $file)) { throw "파일 없음: $file" }
  if ($file -match "\.m?js$") { node --check $file; if ($LASTEXITCODE -ne 0) { throw "구문 오류: $file" } }
}
if (-not $SkipTests) {
  node --test tools/qa/ship-engine.test.mjs tools/qa/auth.test.mjs tools/qa/order-flow.test.mjs tools/qa/merge-flow.test.mjs tools/qa/flow-reconcile.test.mjs tools/qa/flow-state.test.mjs tools/qa/stock-ledger.test.mjs tools/qa/set-password.test.mjs tools/qa/collect-range.test.mjs tools/qa/backup.test.mjs 2>&1 | Select-Object -Last 10
  if ($LASTEXITCODE -ne 0) { throw "테스트 실패" }
}
node build.mjs
if ($LASTEXITCODE -ne 0) { throw "로컬 빌드 실패" }
node --check dist/server/index.js
if ($LASTEXITCODE -ne 0) { throw "빌드 결과 구문 오류" }
Write-Host "PC 검사 통과"

Write-Host "2/3 서버 배포(접속 1회)"
$tar = Join-Path $env:TEMP "md-deploy-$stamp.tar"
tar -cf $tar @($Files)
if ($LASTEXITCODE -ne 0) { throw "묶기 실패" }
$b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($tar))
Remove-Item $tar -ErrorAction SilentlyContinue

$list = $Files -join " "
$remote = @"
set -e
rm -rf /tmp/md-deploy; mkdir /tmp/md-deploy
base64 -d <<'MDB64' | tar -xf - -C /tmp/md-deploy
$b64
MDB64
cd /srv/MYPRO/mydesk/app
FILES='$list'
for f in `$FILES; do if [ -e `$f ]; then sudo -n cp -p `$f `$f.bak-$stamp </dev/null; fi; done
for f in `$FILES; do sudo -n cp /tmp/md-deploy/`$f `$f </dev/null; done
restore() { for f in `$FILES; do if [ -e `$f.bak-$stamp ]; then sudo -n cp -p `$f.bak-$stamp `$f </dev/null; else sudo -n rm -f `$f </dev/null; fi; done; node build.mjs >/dev/null 2>&1 </dev/null || true; sudo -n systemctl restart marketdesk </dev/null || true; }
if ! node build.mjs >/tmp/md-build.log 2>&1 </dev/null; then restore; echo DEPLOY_FAILED_BUILD; tail -3 /tmp/md-build.log; exit 1; fi
sudo -n systemctl restart marketdesk </dev/null; sleep 2
code=`$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8788/ </dev/null)
if [ "`$(systemctl is-active marketdesk)" != active ] || [ "`$code" != 200 ]; then restore; echo DEPLOY_FAILED_HEALTH `$code; exit 1; fi
rm -rf /tmp/md-deploy
echo DEPLOY_OK `$code backup=.bak-$stamp
"@
$remote = $remote -replace "`r", ""

$sshArgs = @("-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=30", "-i", $key)
$ok = $false
foreach ($try in 1..2) {
  $out = $remote | ssh @sshArgs $sshHost "bash -s" 2>&1 | Out-String
  if ($out -match "DEPLOY_OK") { $ok = $true; ($out -split "`n") | Where-Object { $_ -match "DEPLOY_" } | ForEach-Object { Write-Host $_.Trim() }; break }
  if ($out -match "DEPLOY_FAILED") { Write-Host $out; throw "서버 배포 실패(자동 복원됨)" }
  if ($try -eq 1) { Write-Host "접속 실패, 75초 뒤 한 번 더 시도합니다."; Start-Sleep 75 }
}
if (-not $ok) { throw "서버에 접속하지 못했습니다." }
Write-Host "3/3 완료 (백업 이름 .bak-$stamp)"
