# Workspace MCP 호출용 토큰 (auth.py가 만든 파일을 읽고, 만료 5분 전에 갱신)
from pathlib import Path
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

TOKEN = Path(__file__).resolve().parent / ".secrets" / "workspace_token.json"


class TokenRelay:
    def __init__(self):
        if not TOKEN.exists():
            raise FileNotFoundError(f"{TOKEN} 가 없어요. 먼저 python auth.py 를 실행하세요.")
        self._creds = Credentials.from_authorized_user_file(str(TOKEN))

    def get_token(self) -> str:
        if not self._creds.valid or self._creds.expiry is None or self._near_expiry():
            self._creds.refresh(Request())
        return self._creds.token or ""

    def _near_expiry(self) -> bool:
        import datetime
        return datetime.datetime.utcnow() >= self._creds.expiry - datetime.timedelta(minutes=5)


relay = TokenRelay()


def auth_header_provider(tool_context=None) -> dict[str, str]:
    return {"Authorization": f"Bearer {relay.get_token()}"}
