# holeman-harness 저장소의 지침·스킬·에이전트·커맨드를 Windows 의 ~/.claude/ 에 연결한다.
#
#   미리보기:  powershell -ExecutionPolicy Bypass -File link.ps1 -DryRun
#   설치:      powershell -ExecutionPolicy Bypass -File link.ps1
#   해제:      powershell -ExecutionPolicy Bypass -File link.ps1 -Unlink
#
# 훅·settings.json·statusline·codex·비공개 오버레이 층은 연결하지 않는다 (macOS 전제라 아직 Windows 에서 검증하지 않았다).
# 폴더는 정션으로 건다 — 심볼릭 링크와 달리 관리자 권한이나 개발자 모드가 필요 없다.
# CLAUDE.md 는 파일이라 정션을 못 쓴다. 저장소 원본을 @import 하는 파일을 생성한다.
# 이 파일은 UTF-8 BOM 을 유지한다 — Windows PowerShell 5.1 은 BOM 이 없으면 한글을 깨뜨린다.
param(
  [switch]$DryRun,
  [switch]$Unlink,
  [string]$ClaudeDir = (Join-Path $HOME '.claude')
)
$ErrorActionPreference = 'Stop'

$RepoDir = (Resolve-Path $PSScriptRoot).ProviderPath.TrimEnd('\')
$ClaudeDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ClaudeDir).TrimEnd('\')
$BackupDir = Join-Path $ClaudeDir ('pre-link-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$Marker = '<!-- holeman-harness: link.ps1 generated -->'
$ClaudeMd = Join-Path $ClaudeDir 'CLAUDE.md'

function Get-Entry($Path) { Get-Item -LiteralPath $Path -Force -ErrorAction Ignore }

function Test-RepoLink($Entry) {
  if (-not $Entry -or $Entry.LinkType -ne 'Junction') { return $false }
  $target = [string](@($Entry.Target)[0])
  return $target.StartsWith("$RepoDir\", [StringComparison]::OrdinalIgnoreCase)
}

function Test-GeneratedClaudeMd {
  if (-not (Test-Path -LiteralPath $ClaudeMd -PathType Leaf)) { return $false }
  return [IO.File]::ReadAllText($ClaudeMd).StartsWith($Marker)
}

function Remove-Link($Path) {
  if ($DryRun) { "  [dry-run] unlink $Path"; return }
  # 정션 자체만 지운다. 재귀 삭제는 저장소 원본까지 지울 수 있어 쓰지 않는다.
  [IO.Directory]::Delete($Path, $false)
  "unlink: $Path"
}

function Backup-Entry($Path) {
  $dst = Join-Path $BackupDir $Path.Substring($ClaudeDir.Length + 1)
  if ($DryRun) { "  [dry-run] backup $Path -> $dst"; return }
  New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
  Move-Item -LiteralPath $Path -Destination $dst
  "backup: $Path -> $dst"
}

function Add-Link($Source, $Path) {
  $entry = Get-Entry $Path
  if ((Test-RepoLink $entry) -and ([string](@($entry.Target)[0])).TrimEnd('\') -eq $Source) { "ok:     $Path"; return }
  if (Test-RepoLink $entry) { Remove-Link $Path }
  elseif ($entry) { Backup-Entry $Path }
  if ($DryRun) { "  [dry-run] link $Path -> $Source"; return }
  New-Item -ItemType Directory -Force (Split-Path $Path) | Out-Null
  New-Item -ItemType Junction -Path $Path -Value $Source | Out-Null
  "link:   $Path -> $Source"
}

function Get-ClaudeMdText {
  $source = Join-Path $RepoDir 'CLAUDE.md'
  $userHome = $HOME.TrimEnd('\')
  if ($source.StartsWith("$userHome\", [StringComparison]::OrdinalIgnoreCase)) { $source = '~' + $source.Substring($userHome.Length) }
  $import = '@' + $source.Replace('\', '/')
  return @"
$Marker

$import

# Windows 보충 규칙

공통 지침은 macOS 기준이다. 이 PC 에서는 아래가 우선한다. 공통 규칙은 저장소의 ``CLAUDE.md`` 를 고치고, 이 파일은 ``link.ps1`` 이 다시 만들므로 직접 고치지 않는다.

- 하네스의 훅은 이 PC 에 연결돼 있지 않다. 공통 지침이 "훅이 검사한다"고 한 규칙은 스스로 지킨다.
- 포트 점유 확인은 ``lsof -ti:<포트>`` 대신 ``Get-NetTCPConnection -LocalPort <포트> -State Listen`` 을 쓴다.
- ``python3`` 가 Microsoft Store 연결 파일일 수 있다. Python 스크립트를 부르기 전에 ``python --version`` 으로 실제 설치를 확인한다.
- 하네스 저장소를 고칠 때는 줄바꿈을 LF 로 유지한다. macOS 와 같이 쓰는 파일이다.
"@.Replace("`r`n", "`n") + "`n"
}

function Get-StaleLinks {
  $skills = Join-Path $ClaudeDir 'skills'
  if (-not (Test-Path -LiteralPath $skills)) { return }
  Get-ChildItem -LiteralPath $skills -Force | Where-Object {
    (Test-RepoLink $_) -and -not (Test-Path -LiteralPath (Join-Path ([string](@($_.Target)[0])) 'SKILL.md'))
  }
}

if ($Unlink) {
  $paths = @('agents', 'commands' | ForEach-Object { Join-Path $ClaudeDir $_ })
  $skills = Join-Path $ClaudeDir 'skills'
  if (Test-Path -LiteralPath $skills) { $paths += @(Get-ChildItem -LiteralPath $skills -Force | ForEach-Object { $_.FullName }) }
  foreach ($path in $paths) { if (Test-RepoLink (Get-Entry $path)) { Remove-Link $path } }
  if (Test-GeneratedClaudeMd) {
    if ($DryRun) { "  [dry-run] remove $ClaudeMd" } else { Remove-Item -LiteralPath $ClaudeMd; "remove: $ClaudeMd" }
  }
  "해제 끝. 설치 때 백업한 파일이 있으면 $ClaudeDir\pre-link-backup-* 에서 직접 옮긴다."
  return
}

foreach ($link in @(Get-StaleLinks)) { Remove-Link $link.FullName }

# skills 는 폴더째 걸지 않는다 — Claude Code 가 ~/.claude/skills/synced 를 따로 쓴다.
Get-ChildItem -LiteralPath (Join-Path $RepoDir 'skills') -Directory |
  Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md') } |
  ForEach-Object { Add-Link $_.FullName (Join-Path $ClaudeDir "skills\$($_.Name)") }

foreach ($kind in 'agents', 'commands') { Add-Link (Join-Path $RepoDir $kind) (Join-Path $ClaudeDir $kind) }

$text = Get-ClaudeMdText
if ((Test-GeneratedClaudeMd) -and [IO.File]::ReadAllText($ClaudeMd) -ceq $text) { "ok:     $ClaudeMd" }
else {
  if ((Get-Entry $ClaudeMd) -and -not (Test-GeneratedClaudeMd)) { Backup-Entry $ClaudeMd }
  if ($DryRun) { "  [dry-run] generate $ClaudeMd" }
  else {
    New-Item -ItemType Directory -Force $ClaudeDir | Out-Null
    [IO.File]::WriteAllText($ClaudeMd, $text, (New-Object Text.UTF8Encoding $false))
    "gen:    $ClaudeMd"
  }
}

if ($DryRun) { 'dry-run — 아무것도 바꾸지 않았다.' } else { '완료. 새 세션부터 적용된다.' }
