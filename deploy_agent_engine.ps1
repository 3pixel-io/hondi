# 혼디를 Agent Runtime(Vertex AI Agent Engine)에 올린다 → Gemini Enterprise에 등록할 수 있게 (F-06)
# 실행: powershell -ExecutionPolicy Bypass -File .\deploy_agent_engine.ps1
# 기존 Cloud Run 웹 앱은 그대로 둔다. 캘린더는 Gemini Enterprise 사용자 본인 권한(HONDI_GE_AUTH_ID)으로 쓴다.
param(
  [string]$Region = "us-central1",
  [string]$AuthId = "hondi-calendar"
)
# 외부 명령(gcloud, uv)이 안내·경고를 오류 출력으로 내보내도 멈추지 않게 하고, 성공 여부는 종료 코드로만 판단한다
$ErrorActionPreference = "Continue"
$PROJECT = "iceu-706"
$ROOT = $PSScriptRoot
$BUILD = Join-Path $ROOT "build\agent_engine"
$AGENT = Join-Path $BUILD "hondi"

Write-Host "== 0. 확인"
$account = gcloud config get-value account 2>$null
Write-Host "gcloud 계정: $account / 프로젝트: $PROJECT / 지역: $Region"
gcloud services enable aiplatform.googleapis.com discoveryengine.googleapis.com storage.googleapis.com --project $PROJECT
if ($LASTEXITCODE -ne 0) { Write-Host "API를 켜지 못했어요. 위 오류를 붙여 주세요." -ForegroundColor Red; exit 1 }

Write-Host "== 0-1. 배포 도구 설치 (Vertex AI SDK, 처음 한 번)"
uv pip install --quiet "google-cloud-aiplatform[agent_engines,adk]"
if ($LASTEXITCODE -ne 0) { Write-Host "Vertex AI SDK 설치에 실패했어요. 위 오류를 붙여 주세요." -ForegroundColor Red; exit 1 }

Write-Host "== 1. 올릴 폴더 만들기 (build\agent_engine\hondi)"
if (Test-Path $BUILD) { Remove-Item -Recurse -Force $BUILD }
New-Item -ItemType Directory -Force $AGENT | Out-Null
Get-ChildItem (Join-Path $ROOT "hondi") -Force | Where-Object { $_.Name -notin @(".env", "__pycache__", "runtime.env") } |
  ForEach-Object { Copy-Item $_.FullName -Destination $AGENT -Recurse -Force }
New-Item -ItemType Directory -Force (Join-Path $AGENT "participant_mcp") | Out-Null
Copy-Item (Join-Path $ROOT "participant_mcp\server.py") (Join-Path $AGENT "participant_mcp\server.py")
Copy-Item (Join-Path $ROOT "participant_mcp\demo_participants.json") (Join-Path $AGENT "participant_mcp\demo_participants.json")
# 배포 도구가 만드는 시작 코드는 "지금 설치된 ADK 버전" 기준이다. 컨테이너에도 같은 버전을 깔아야 시작된다
# (requirements.txt의 버전과 내 PC 버전이 어긋나면 컨테이너가 뜨지 않으므로, 항상 내 PC 버전으로 맞춘다)
$adkVer = (uv run python -c "import importlib.metadata as m; print(m.version('google-adk'))").Trim()
Write-Host "설치된 ADK 버전: $adkVer (컨테이너에도 같은 버전)"
$req = Get-Content (Join-Path $ROOT "requirements.txt") | Where-Object { $_ -notmatch "^\s*google-adk" -and $_.Trim() -ne "" }
$req += @("google-adk==$adkVer", "google-cloud-aiplatform[agent_engines,adk]", "httpx", "pydantic")
$req | Set-Content -Encoding UTF8 (Join-Path $AGENT "requirements.txt")
# 실행 설정 (비밀 정보 없음). agent.py가 runtime.env를 읽는다
@"
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=$PROJECT
GOOGLE_CLOUD_LOCATION=global
GEMINI_MODEL=gemini-3.5-flash
HONDI_FALLBACK_MODEL=gemini-3.5-flash-lite
HONDI_PARALLEL=1
HONDI_GE_AUTH_ID=$AuthId
"@ | Set-Content -Encoding UTF8 (Join-Path $AGENT "runtime.env")
Get-ChildItem -Recurse $AGENT -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

Write-Host "== 2. 배포 (5~15분)"
$help = (uv run adk deploy agent_engine --help 2>&1 | Out-String)
$args2 = @("run", "adk", "deploy", "agent_engine", "--project", $PROJECT, "--region", $Region, "--display_name", "hondi")
# 로컬과 같은 Python 3.12로 컨테이너를 만든다 (기본값은 3.11)
if ($help -match "--python_version") { $args2 += @("--python_version", "3.12") }
# 이미 hondi 인스턴스가 있으면 새로 만들지 않고 그것을 고친다
if ($help -match "--update_if_exists") { $args2 += "--update_if_exists" }
if ($false) {  # --staging_bucket은 더 이상 쓰지 않는다
  $bucket = "gs://$PROJECT-hondi-staging"
  gcloud storage buckets describe $bucket --project $PROJECT *> $null
  if ($LASTEXITCODE -ne 0) {
    Write-Host "임시 저장소가 없어서 새로 만들어요: $bucket"
    gcloud storage buckets create $bucket --project $PROJECT --location $Region
    if ($LASTEXITCODE -ne 0) { Write-Host "임시 저장소를 만들지 못했어요. 위 오류를 붙여 주세요." -ForegroundColor Red; exit 1 }
  }
  $args2 += @("--staging_bucket", $bucket)
}
if ($help -match "--description") { $args2 += @("--description", "같이 할 사람이 없을 때 모임을 만들어 주는 관심사 모임 에이전트 (시범: 제주)") }
$args2 += $AGENT
# Windows 한글 콘솔(cp949)에서 배포 도구가 이모지(🎉)를 출력하다 실패하지 않게 UTF-8로 맞춘다
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
Write-Host ("실행: uv " + ($args2 -join " "))
& uv @args2 2>&1 | Tee-Object -Variable shown   # 진행 로그는 화면에 바로 보이고, 끝나면 실패 여부를 글자로도 확인
$code = $LASTEXITCODE
$out = $shown | Out-String
$deployed = $out -match "Deployed to Agent Platform: (projects/\S+)"
if (-not $deployed -and ($code -ne 0 -or $out -match "Deploy failed|Traceback|Error:")) {
  Write-Host "배포 명령이 실패했어요. 위 오류와 아래 도움말을 함께 붙여 주세요." -ForegroundColor Red
  Write-Host "컨테이너 시작 실패면 아래 명령으로 로그를 보고 붙여 주세요:" -ForegroundColor Yellow
  Write-Host "gcloud logging read 'resource.type:ReasoningEngine' --project iceu-706 --freshness 30m --limit 40 --format 'value(textPayload)'"
  exit 1
}
Write-Host "== 3. 결과"
if ($deployed) { Write-Host "배포 완료: $($Matches[1])" -ForegroundColor Green }
Write-Host "위 출력에서 'reasoningEngines/숫자' 로 끝나는 리소스 이름을 복사해 두세요. Gemini Enterprise 등록 때 씁니다."
