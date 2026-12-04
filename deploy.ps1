# 혼디 Cloud Run 배포 (혼디 VS Code 터미널에서 실행: 캠프 계정 gcloud가 잡혀 있어야 함)
# 사용: .\deploy.ps1            → 본인만 접속 (기본, 권장)
#       .\deploy.ps1 -Public    → 누구나 접속 (발표 때만. 끝나면 다시 .\deploy.ps1 로 닫기)
# 비밀 정보는 화면에 출력하지 않는다. 캘린더 토큰은 Secret Manager에만 올린다.
param([switch]$Public)

$ErrorActionPreference = "Stop"
$PROJECT = "iceu-706"
$REGION  = "asia-northeast3"
$SERVICE = "hondi-agent"
$SA_NAME = "hondi-agent"
$SA      = "$SA_NAME@$PROJECT.iam.gserviceaccount.com"
$SECRET  = "hondi-workspace-token"
$TOKEN   = ".secrets\workspace_token.json"

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }

Step "0. 확인"
$account = gcloud config get-value account 2>$null
Write-Host "gcloud 계정: $account / 프로젝트: $PROJECT"
if (-not (Test-Path $TOKEN)) { throw "$TOKEN 이 없어요. 먼저 python auth.py 를 실행하세요." }
gcloud config set project $PROJECT | Out-Null

Step "1. API 켜기"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  secretmanager.googleapis.com aiplatform.googleapis.com calendarmcp.googleapis.com calendar-json.googleapis.com

Step "2. 실행용 서비스 계정 ($SA_NAME)"
$ErrorActionPreference = "Continue"
gcloud iam service-accounts describe $SA 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
  gcloud iam service-accounts create $SA_NAME --display-name "hondi Cloud Run runtime"
  Start-Sleep -Seconds 10
}
$ErrorActionPreference = "Stop"
gcloud projects add-iam-policy-binding $PROJECT --member "serviceAccount:$SA" --role roles/aiplatform.user --condition=None | Out-Null
Write-Host "Gemini 호출 권한(aiplatform.user) 부여"

Step "3. 캘린더 토큰을 Secret Manager에 올리기 ($SECRET)"
$ErrorActionPreference = "Continue"
gcloud secrets describe $SECRET 2>$null | Out-Null
$exists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if ($exists) {
  gcloud secrets versions add $SECRET --data-file $TOKEN | Out-Null
  Write-Host "새 버전으로 올림"
} else {
  gcloud secrets create $SECRET --replication-policy automatic --data-file $TOKEN | Out-Null
  Write-Host "새 비밀 만듦"
}
gcloud secrets add-iam-policy-binding $SECRET --member "serviceAccount:$SA" --role roles/secretmanager.secretAccessor | Out-Null
Write-Host "실행 계정에 읽기 권한 부여"

Step "4. Cloud Run 배포 (빌드 포함, 5~10분)"
$access = if ($Public) { "--allow-unauthenticated" } else { "--no-allow-unauthenticated" }
# 이미 배포된 적이 있으면 그 주소를 화면 허용 주소로 넘긴다 (처음이면 localhost만)
$ErrorActionPreference = "Continue"
$prevUrl = gcloud run services describe $SERVICE --project $PROJECT --region $REGION --format "value(status.url)" 2>$null
$ErrorActionPreference = "Stop"
if (-not $prevUrl) { $prevUrl = "http://localhost:8080" }
Write-Host "화면 허용 주소: http://localhost:8080, $prevUrl"
gcloud run deploy $SERVICE `
  --project $PROJECT --region $REGION --source . --quiet `
  --service-account $SA `
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=global,GEMINI_MODEL=gemini-3.5-flash,HONDI_PARALLEL=1,HONDI_PUBLIC_ORIGIN=$prevUrl" `
  --set-secrets "/app/.secrets/workspace_token.json=${SECRET}:latest" `
  --min-instances 0 --max-instances 1 --session-affinity `
  --memory 1Gi --cpu 1 --timeout 300 `
  $access

Step "5. 결과"
$url = gcloud run services describe $SERVICE --project $PROJECT --region $REGION --format "value(status.url)"
Write-Host "서비스 주소: $url"
if ($Public) {
  Write-Host "누구나 접속 가능 상태예요. 발표가 끝나면 .\deploy.ps1 로 다시 닫으세요." -ForegroundColor Yellow
} else {
  Write-Host "본인만 접속 가능해요. 브라우저로 보려면 아래를 실행한 뒤 http://localhost:8080 을 여세요:"
  Write-Host "  gcloud run services proxy $SERVICE --project $PROJECT --region $REGION --port 8080"
}
