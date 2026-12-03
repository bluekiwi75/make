# 마켓데스크 운영 서버 백업을 이 PC 로 받아 온다(서버 밖 사본). 서버 디스크가 고장 나도 복구할 수 있게 하는 용도.
#  - 받는 것: 최신 DB 백업 1개(/srv/MYPRO/mydesk/backup/marketdesk-*.sqlite3) → db\ (최근 30개)
#             server.env(저장된 판매처 API 키를 푸는 키)·accounts.json(로그인 해시) → key\ (바뀐 때만, 최근 3개)
#  - session.key 는 받지 않는다(잃어도 모두 다시 로그인하면 끝).
#  - 확인: 크기 → sha256 → node verify-backup.mjs(무결성·행 수). 셋 다 통과해야 .part 를 정식 이름으로 바꾼다.
#  - 서버에는 아무것도 쓰지 않는다(읽기만). 접속은 admin + 키.
#  - 받은 파일에는 주문·키 정보가 있으므로 이 폴더를 공유·클라우드 폴더로 옮기지 마세요.
#    server.env 는 한 번 USB·비밀번호 관리자에도 따로 보관해 두세요(같은 디스크만으로는 부족).
# 실행: powershell -ExecutionPolicy Bypass -File "<이 파일>"
param(
  [string]$ServerIp = '61.111.38.122',
  [string]$KeyBase = (Join-Path $HOME '.ssh\designfile_new'),
  [string]$Dest = 'C:\claude\marketdesk-backups',
  [int]$KeepDb = 30,
  [int]$KeepKey = 3
)
$ErrorActionPreference = 'Stop'
$remoteDir = '/srv/MYPRO/mydesk/backup'
$verify = Join-Path $PSScriptRoot 'verify-backup.mjs'
$dbDir = Join-Path $Dest 'db'; $keyDir = Join-Path $Dest 'key'
$first = -not (Test-Path $Dest)
New-Item -ItemType Directory -Force $dbDir, $keyDir | Out-Null
if ($first) { icacls $Dest /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" /grant:r "SYSTEM:(OI)(CI)F" | Out-Null }
$log = Join-Path $Dest 'pull-log.txt'
function Log($m) { $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 }
if ($KeyBase -match '\s') { throw "키 경로에 공백이 있으면 안 됩니다: $KeyBase" }
$ssh = "ssh -i $KeyBase -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 admin@$ServerIp"
function Invoke-Remote([string]$script) {
  $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($script.Replace("`r`n", "`n")))
  $ErrorActionPreference = 'Continue'
  & ssh -i $KeyBase -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 "admin@$ServerIp" "echo $b64 | base64 -d | sudo -n bash" 2>$null
}
# 서버 접속 횟수를 줄인다(서버 방화벽이 30초에 6번까지만 허용). 한 번 접속으로 세 종류 최신 파일의 "이름 크기 해시"를 받는다.
$script:meta = @{}
function Read-RemoteMeta {
  $cmd = 'for p in marketdesk-*.sqlite3 server-*.env accounts-*.json; do f=$(ls -1t DIR/$p 2>/dev/null | head -1); [ -n "$f" ] && echo "$(basename "$f") $(stat -c %s "$f") $(sha256sum "$f" | cut -d" " -f1)"; done'.Replace('DIR', $remoteDir)
  foreach ($line in (Invoke-Remote $cmd)) { if ($line -match '^(\S+) (\d+) ([0-9a-f]{64})$') { $script:meta[$Matches[1]] = [pscustomobject]@{ Name = $Matches[1]; Size = [long]$Matches[2]; Hash = $Matches[3] } } }
}
function Get-RemoteNewest([string]$nameRegex) {
  $hit = $script:meta.Values | Where-Object { $_.Name -match $nameRegex } | Select-Object -First 1
  return $hit
}
function Receive-File($remote, [string]$target) {
  cmd /c "$ssh sudo -n cat $remoteDir/$($remote.Name) > `"$target.part`" 2>nul"
  $got = if (Test-Path "$target.part") { (Get-Item "$target.part").Length } else { 0 }
  if ($got -ne $remote.Size) { Remove-Item "$target.part" -Force -ErrorAction SilentlyContinue; throw "크기가 다릅니다: $($remote.Name) (서버 $($remote.Size) / 받은 $got)" }
  $hash = (Get-FileHash "$target.part" -Algorithm SHA256).Hash.ToLower()
  if ($hash -ne $remote.Hash) { Remove-Item "$target.part" -Force; throw "sha256 이 다릅니다: $($remote.Name)" }
}
function Keep-Newest([string]$dir, [string]$filter, [int]$keep) {
  Get-ChildItem $dir -Filter $filter | Sort-Object Name -Descending | Select-Object -Skip $keep | Remove-Item -Force
}

try {
  Read-RemoteMeta
  # 1) DB
  $db = Get-RemoteNewest '^marketdesk-\d{8}-\d{6}\.sqlite3$'
  if (-not $db) { throw "서버에 DB 백업 파일이 없습니다." }
  $target = Join-Path $dbDir $db.Name
  if ((Test-Path $target) -and ((Get-Item $target).Length -eq $db.Size)) { Log "DB 백업 이미 있음: $($db.Name)" }
  else {
    Receive-File $db $target
    $check = & node $verify "$target.part" 2>&1
    if ($LASTEXITCODE -ne 0) { Remove-Item "$target.part" -Force; throw "DB 백업 검사 실패: $check" }
    Move-Item "$target.part" $target -Force
    Log ("DB 백업 받음: {0} ({1:N0} 바이트, {2})" -f $db.Name, $db.Size, $check)
  }
  Keep-Newest $dbDir 'marketdesk-*.sqlite3' $KeepDb

  # 2) 키·계정 파일: 바뀐 때만
  foreach ($kind in @(@{ Pattern = 'server-*.env'; Regex = '^server-\d{8}-\d{6}\.env$'; Filter = 'server-*.env'; Label = 'server.env' },
                      @{ Pattern = 'accounts-*.json'; Regex = '^accounts-\d{8}-\d{6}\.json$'; Filter = 'accounts-*.json'; Label = 'accounts.json' })) {
    $remote = Get-RemoteNewest $kind.Regex
    if (-not $remote) { Log "$($kind.Label): 서버 백업에 아직 없음"; continue }
    $latest = Get-ChildItem $keyDir -Filter $kind.Filter | Sort-Object Name -Descending | Select-Object -First 1
    if ($latest -and (Get-FileHash $latest.FullName -Algorithm SHA256).Hash.ToLower() -eq $remote.Hash) { Log "$($kind.Label): 바뀐 것 없음"; continue }
    $t = Join-Path $keyDir $remote.Name
    Receive-File $remote $t
    Move-Item "$t.part" $t -Force
    Log "$($kind.Label): 새 사본 받음 ($($remote.Name))"
    Keep-Newest $keyDir $kind.Filter $KeepKey
  }
  exit 0
} catch {
  Log ("실패: " + $_.Exception.Message)
  exit 1
}
