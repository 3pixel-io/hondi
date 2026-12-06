# Gemini Enterprise 등록용 '승인 URI' 만들기 (F-06, 교안 Day6 [실습-고급] 05 · 등록 방식)
# 준비: 콘솔 Google 인증 플랫폼 → 클라이언트 → 웹 애플리케이션 클라이언트를 만들고
#       (리디렉션 URI 2개 + 'AI 기반 에이전트에 이 클라이언트 사용' 체크) JSON을 .secrets\ge_client.json 으로 저장
# 실행: powershell -ExecutionPolicy Bypass -File .\ge_auth.ps1
# 화면에 '승인 URI'(클라이언트 ID만 들어감)를 보여 주고 클립보드에 복사한다.
# 클라이언트 보안 비밀번호는 화면에 띄우지 않는다. 콘솔에 넣을 때 JSON 파일을 메모장으로 열어 직접 복사한다.
param([string]$AuthName = "hondi-calendar")
$ErrorActionPreference = "Continue"
$file = Join-Path $PSScriptRoot ".secrets\ge_client.json"
if (-not (Test-Path $file)) { Write-Host "$file 가 없어요. 웹 애플리케이션 클라이언트 JSON을 이 이름으로 저장해 주세요." -ForegroundColor Red; exit 1 }
$c = (Get-Content $file -Raw | ConvertFrom-Json).web
if (-not $c) { Write-Host "웹 애플리케이션 유형의 클라이언트가 아니에요. 유형을 '웹 애플리케이션'으로 다시 만들어 주세요." -ForegroundColor Red; exit 1 }

$redirect = [uri]::EscapeDataString("https://vertexaisearch.cloud.google.com/static/oauth/oauth.html")
# 혼디가 쓰는 캘린더 범위만 (교안 ge-oauth.txt의 캘린더 3개)
$scopes = @(
  "https://www.googleapis.com/auth/calendar.events",
  "https://www.googleapis.com/auth/calendar.calendars",
  "https://www.googleapis.com/auth/calendar.readonly"
) | ForEach-Object { [uri]::EscapeDataString($_) }
$authUri = "https://accounts.google.com/o/oauth2/v2/auth?client_id=$($c.client_id)&redirect_uri=$redirect&scope=$($scopes -join '%20')&include_granted_scopes=true&response_type=code&access_type=offline&prompt=consent"

Write-Host ""
Write-Host "== Gemini Enterprise 콘솔 → 에이전트 추가 → 승인 추가 에 넣을 값" -ForegroundColor Cyan
Write-Host "승인 이름        : $AuthName   (hondi\runtime.env 의 HONDI_GE_AUTH_ID 와 같아야 함)"
Write-Host "클라이언트 ID    : $($c.client_id)"
Write-Host "클라이언트 보안 비밀번호 : .secrets\ge_client.json 을 메모장으로 열어 client_secret 값을 직접 복사"
Write-Host "토큰 URI         : https://oauth2.googleapis.com/token"
Write-Host "승인 URI (한 줄, 클립보드에 복사됨):"
Write-Host $authUri
Set-Clipboard -Value $authUri
