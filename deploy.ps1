# 혼디 Cloud Run 배포 (혼디 VS Code 터미널에서 실행: 캠프 계정 gcloud가 잡혀 있어야 함)
# 사용: .\deploy.ps1             → 누구나 접속 (캘린더 등록까지. 대신 접속 주소별 10분에 검색 40번·등록 시작 6번, 전체 제한)
#       .\deploy.ps1 -Private    → 본인만 접속 (프록시로만)
#       .\deploy.ps1 -Warm       → 서버를 항상 켜 둠 (최소 인스턴스 1: 점검·발표 기간용. 열린 모임·대기·대화가 잠들어 사라지지 않게, 첫 접속도 빠르게)
#       .\deploy.ps1 -Warm -NoGuests → 캘린더 일정에 참석자(@example.com)를 넣지 않음 (Google 캘린더 사용 한도에 걸렸을 때)
#       (-Open 은 예전 옵션: 이제 기본이라 붙여도 같음. 입장 코드는 없앰)
# 비밀 정보는 화면에 출력하지 않는다. 캘린더 토큰은 Secret Manager에만 올린다.
param([switch]$Private, [switch]$Open, [switch]$Warm, [switch]$NoGuests)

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
$access = if ($Private) { "--no-allow-unauthenticated" } else { "--allow-unauthenticated" }
gcloud run deploy $SERVICE `
  --project $PROJECT --region $REGION --source . --quiet `
  --service-account $SA `
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=global,GEMINI_MODEL=gemini-3.5-flash,HONDI_FALLBACK_MODEL=gemini-3.5-flash-lite,HONDI_PARALLEL=1,HONDI_NO_GUESTS=$(if ($NoGuests) { 1 } else { 0 })" `
  --set-secrets "/app/.secrets/workspace_token.json=${SECRET}:latest" `
  --min-instances $(if ($Warm) { 1 } else { 0 }) --max-instances 1 --session-affinity `
  --memory 1Gi --cpu 1 --timeout 300 `
  $access

Step "5. 결과"
$url = gcloud run services describe $SERVICE --project $PROJECT --region $REGION --format "value(status.url)"
Write-Host "서비스 주소: $url"
if ($Private) {
  Write-Host "본인만 접속 가능해요. 브라우저로 보려면 아래를 실행한 뒤 http://localhost:8080 을 여세요:"
  Write-Host "  gcloud run services proxy $SERVICE --project $PROJECT --region $REGION --port 8080"
} else {
  Write-Host "누구나 접속 가능해요. 캘린더 등록까지 되고, 접속 주소별·전체 호출 제한이 걸려 있어요." -ForegroundColor Yellow
  Write-Host "공개가 조직 정책으로 막혔다면 -Private 로 다시 배포하세요."
}
