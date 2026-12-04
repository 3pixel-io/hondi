# Google Calendar 로그인 (한 번만 실행)
# Day6 실습 auth.py를 고친 버전: 기존 gcloud 인증 파일(ADC)을 덮어쓰지 않고
# 혼디 폴더 안 .secrets/workspace_token.json 에만 저장한다. (세컨룩의 Vertex 인증은 그대로 유지)
# 사용: python auth.py   → 브라우저가 열리면 캘린더를 쓸 계정으로 로그인하고 허용
import json
from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

ROOT = Path(__file__).resolve().parent
CLIENT_SECRET = ROOT / "client_secret.json"
TOKEN = ROOT / ".secrets" / "workspace_token.json"
SCOPES = ["https://www.googleapis.com/auth/calendar"]  # 동의 화면 '데이터 액세스'에도 같은 범위를 넣어야 함

if not CLIENT_SECRET.exists():
    raise SystemExit(f"client_secret.json이 없어요: {CLIENT_SECRET}\nGCP 콘솔에서 데스크톱 앱 OAuth 클라이언트 JSON을 내려받아 이 이름으로 두세요.")

flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), scopes=SCOPES)
creds = flow.run_local_server(port=8085, prompt="consent", access_type="offline", open_browser=True)
if not creds.refresh_token:
    raise SystemExit("refresh token이 없어요. https://myaccount.google.com/permissions 에서 앱 권한을 지우고 다시 실행하세요.")

TOKEN.parent.mkdir(exist_ok=True)
TOKEN.write_text(creds.to_json(), encoding="utf-8")
print(f"완료: {TOKEN} 에 저장했어요. 이 파일은 GitHub·zip에 넣지 마세요 (.gitignore 처리됨).")
