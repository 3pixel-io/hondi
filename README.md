# 혼디 (Hondi)

> 제주어로 '함께'. 모임이 없으면 만들어 주는 제주 관심사 모임 에이전트.

제주에서 관심사가 맞는 사람을 찾지 못하는 2030 청년을 위해, 비슷한 사람을 모으고 일정을 맞춰 첫 모임을 Google 캘린더에 등록해 주는 멀티 에이전트입니다. Google Cloud AI Agent Master Camp (제주) 개인 프로젝트입니다.

## 구조 (현재)

| 경로 | 내용 |
| --- | --- |
| `hondi/` | 혼디 루트 에이전트: 프로필 → 병렬 탐색(Google 검색) → 정리 → 매칭 |
| `participant_mcp/` | 참가자 MCP 서버 (데모 참가자, 조건 완화 순서를 코드로 고정) |
| `calendar_check/` | 1단계 연결 확인용 ADK 에이전트 (Calendar MCP로 내 일정 읽기) |
| `auth.py` | Calendar OAuth 로그인. 토큰은 `.secrets/`에만 저장 |
| `workspace_auth.py` | MCP 호출용 토큰 갱신 (TokenRelay) |
| `list_calendar_tools.py` | Calendar MCP 도구 목록 출력 |
| `docs/` | 기획서, PRD, Tech Stack PRD, 디자인 시스템 PRD |

## 로컬 실행

```powershell
uv venv --python 3.12
uv pip install -r requirements.txt
copy calendar_check\.env.example calendar_check\.env   # 프로젝트 ID 입력
copy hondi\.env.example hondi\.env
python auth.py                 # client_secret.json 필요 (커밋 금지)
python list_calendar_tools.py
adk web .
```

## 배포

Cloud Run(asia-northeast3)에 배포할 예정입니다 (12-06).

## 보안

- API 키를 쓰지 않습니다. Gemini는 프로젝트 인증(ADC)을 씁니다.
- `.env`, `client_secret.json`, `.secrets/`는 커밋·제출 zip에 넣지 않습니다.
