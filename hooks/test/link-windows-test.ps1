# link.ps1 검증 — 임시 폴더를 ~/.claude 대신 쓴다. 실제 설정은 건드리지 않는다.
#   powershell -ExecutionPolicy Bypass -File hooks\test\link-windows-test.ps1
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).ProviderPath
$script = Join-Path $repo 'link.ps1'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('hl-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$c = Join-Path $tmp 'c'
$script:failed = 0

function Assert-That($Name, $Condition) {
  if ($Condition) { "PASS $Name" } else { "FAIL $Name"; $script:failed++ }
}
function Get-RepoSnapshot {
  (Get-ChildItem -LiteralPath $repo -Recurse -File -Force | Where-Object { $_.FullName -notmatch '\\\.git\\' } |
    ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }) -join "`n"
}

try {
  New-Item -ItemType Directory "$c\skills\synced", "$c\skills\tdd", "$c\agents" -Force | Out-Null
  Set-Content "$c\skills\synced\keep.txt" 'keep'
  Set-Content "$c\skills\tdd\SKILL.md" 'mine'
  Set-Content "$c\agents\mine.md" 'mine'
  Set-Content "$c\CLAUDE.md" 'mine'
  Set-Content "$c\settings.json" '{"theme":"auto"}'
  $repoBefore = Get-RepoSnapshot

  & $script -DryRun -ClaudeDir $c | Out-Null
  Assert-That '미리보기는 아무것도 바꾸지 않는다' ((Get-Content "$c\CLAUDE.md") -eq 'mine' -and -not (Test-Path "$c\commands") -and -not (Get-ChildItem $c -Filter 'pre-link-backup-*'))

  & $script -ClaudeDir $c | Out-Null
  $expected = @(Get-ChildItem "$repo\skills" -Directory | Where-Object { Test-Path "$($_.FullName)\SKILL.md" }).Count
  $linked = @(Get-ChildItem "$c\skills" | Where-Object { $_.LinkType -eq 'Junction' }).Count
  Assert-That "스킬 $expected 개를 연결한다" ($expected -gt 0 -and $linked -eq $expected)
  Assert-That 'SKILL.md 없는 폴더는 연결하지 않는다' (-not (Test-Path "$c\skills\redis-expert-workspace"))
  Assert-That '에이전트와 커맨드를 연결한다' ((Test-Path "$c\agents\code-reviewer.md") -and (Test-Path "$c\commands\plan.md"))
  Assert-That 'synced 스킬은 그대로 둔다' ((Get-Content "$c\skills\synced\keep.txt") -eq 'keep')
  Assert-That 'settings.json 은 그대로 둔다' ((Get-Content "$c\settings.json") -eq '{"theme":"auto"}')
  $backup = @(Get-ChildItem $c -Filter 'pre-link-backup-*')
  Assert-That '겹치는 파일을 백업한다' ($backup.Count -eq 1 -and (Get-Content "$($backup[0].FullName)\CLAUDE.md") -eq 'mine' -and (Get-Content "$($backup[0].FullName)\agents\mine.md") -eq 'mine' -and (Get-Content "$($backup[0].FullName)\skills\tdd\SKILL.md") -eq 'mine')
  $md = [IO.File]::ReadAllText("$c\CLAUDE.md")
  $import = ([regex]::Match($md, '(?m)^@(.+)$')).Groups[1].Value
  Assert-That 'import 경로가 저장소 CLAUDE.md 를 가리킨다' ((Resolve-Path $import).ProviderPath -eq "$repo\CLAUDE.md")
  Assert-That '생성한 CLAUDE.md 의 한글이 온전하다' ($md.Contains('보충 규칙') -and -not $md.Contains("`r"))

  $again = & $script -ClaudeDir $c
  Assert-That '다시 실행해도 바뀌는 것이 없다' (-not ($again -match '^(link|gen|backup|unlink):') -and @(Get-ChildItem $c -Filter 'pre-link-backup-*').Count -eq 1)

  & $script -Unlink -ClaudeDir $c | Out-Null
  $left = @(Get-ChildItem "$c\skills").Name
  Assert-That '해제하면 링크와 생성 파일만 지운다' ($left -eq 'synced' -and -not (Test-Path "$c\agents") -and -not (Test-Path "$c\commands") -and -not (Test-Path "$c\CLAUDE.md"))
  Assert-That '저장소 원본은 바뀌지 않는다' ((Get-RepoSnapshot) -ceq $repoBefore)
}
finally {
  if (Test-Path $c) {
    & $script -Unlink -ClaudeDir $c | Out-Null
    $links = @(Get-ChildItem $c -Recurse -Force | Where-Object { $_.LinkType })
    if ($links.Count -eq 0) { Remove-Item -LiteralPath $tmp -Recurse -Force } else { "임시 폴더에 링크가 남아 지우지 않았다: $tmp" }
  }
}
if ($script:failed) { "실패 $script:failed 건"; exit 1 }
'모두 통과'
