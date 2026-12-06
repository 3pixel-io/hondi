# Gemini Enterprise 승인(hondi-calendar)이 쓰는 OAuth 클라이언트를 다른 웹 클라이언트로 바꾼다
# 쓰는 때: 'The OAuth client was not found (invalid_client)'가 계속 날 때, 이미 동작한 클라이언트로 교체
# 실행: powershell -ExecutionPolicy Bypass -File .\ge_auth_switch.ps1
# 클라이언트 ID는 화면에 입력하고, 보안 비밀번호는 가려진 입력으로 받아 Google로 바로 보낸다(파일·화면에 남기지 않음)
param([string]$AuthName = "hondi-calendar")
$ErrorActionPreference = "Continue"
$PROJECT = "iceu-706"
$base = "https://discoveryengine.googleapis.com/v1alpha/projects/$PROJECT/locations/global/authorizations"
$token = gcloud auth print-access-token
$h = @{ Authorization = "Bearer $token"; "X-Goog-User-Project" = $PROJECT }

$list = Invoke-RestMethod -Uri $base -Headers $h
$auth = $list.authorizations | Where-Object { $_.displayName -eq $AuthName -or $_.name -like "*/$AuthName" } | Select-Object -First 1
if (-not $auth) { Write-Host "승인 '$AuthName'을 찾지 못했어요." -ForegroundColor Red; exit 1 }
Write-Host "바꿀 승인: $($auth.name)"
Write-Host "지금 클라이언트 ID: [$($auth.serverSideOauth2.clientId)]"

$clientId = (Read-Host "새 클라이언트 ID (…apps.googleusercontent.com)").Trim()
$sec = Read-Host "새 클라이언트 보안 비밀번호 (화면에 안 보임)" -AsSecureString
$secret = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()

$redirect = [uri]::EscapeDataString("https://vertexaisearch.cloud.google.com/static/oauth/oauth.html")
$scopes = @(
  "https://www.googleapis.com/auth/calendar.events",
  "https://www.googleapis.com/auth/calendar.calendars",
  "https://www.googleapis.com/auth/calendar.readonly"
) | ForEach-Object { [uri]::EscapeDataString($_) }
$authUri = "https://accounts.google.com/o/oauth2/v2/auth?client_id=$clientId&redirect_uri=$redirect&scope=$($scopes -join '%20')&include_granted_scopes=true&response_type=code&access_type=offline&prompt=consent"

$body = @{ serverSideOauth2 = @{ clientId = $clientId; clientSecret = $secret; authorizationUri = $authUri; tokenUri = "https://oauth2.googleapis.com/token" } } | ConvertTo-Json -Depth 5
try {
  $r = Invoke-RestMethod -Method Patch -Uri "https://discoveryengine.googleapis.com/v1alpha/$($auth.name)?updateMask=serverSideOauth2" -Headers $h -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
  Write-Host "바꿨어요. 이제 클라이언트 ID: $($r.serverSideOauth2.clientId)" -ForegroundColor Green
} catch {
  Write-Host "바꾸지 못했어요: $($_.Exception.Message)" -ForegroundColor Red
  if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
  exit 1
}
