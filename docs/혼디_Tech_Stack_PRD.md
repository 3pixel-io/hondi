# 혼디 (Hondi) Tech Stack PRD

> 관심사 모임 에이전트 혼디(첫 시범 지역: 제주)를 무엇으로, 어떻게 만들고 배포하는지 정한다.

| 항목 | 내용 |
| --- | --- |
| 문서 상태 | v0.3 (12-05 구현 결과 반영) |
| 작성일 | 2026-12-04 (수정 2026-12-05) |
| 작성자 | 노은철 |
| 기준 문서 | 혼디 기획서 (docx 기준본), 혼디 PRD, 혼디 디자인 시스템 PRD |
| 개발 환경 | Windows, Python 3.12, uv |
| 배포 대상 | Google Cloud Run (asia-northeast3, 서울) |

---

## 1. 요약

혼디는 **Python ADK 멀티 에이전트 하나를 Cloud Run 서비스 하나로** 배포한다. 모델은 Vertex AI Gemini를 프로젝트 인증(ADC)으로 부르고, 바깥과는 MCP 두 개로만 연결한다. 하나는 Google Calendar MCP, 다른 하나는 직접 만든 참가자 MCP다.

선택 기준은 세 가지다.

1. **3일 안에 끝까지 동작할 것**: 이미 연결을 확인했거나 세컨룩에서 써 본 것을 먼저 고른다.
2. **에이전트가 직접 일할 것**: 캘린더에 쓰는 "행동"이 핵심이므로 MCP를 쓴다.
3. **비밀 정보가 코드 밖에 있을 것**: API 키 없이 ADC를 쓰고, OAuth 토큰은 `.secrets/`와 Secret Manager에만 둔다.

---

## 2. 스택 한눈에 보기

| 층 | 선택 | 버전·설정 | 상태 |
| --- | --- | --- | --- |
| 언어 | Python | 3.12 | 확정 |
| 패키지 관리 | uv | `uv venv --python 3.12` | 확정 |
| 에이전트 프레임워크 | Google ADK | `google-adk==2.16.0` (로컬·Agent Runtime과 같은 버전) | 확정 |
| MCP 클라이언트·서버 | MCP Python SDK | `mcp==1.26.0` | 확정 |
| 모델 | Vertex AI Gemini | `gemini-3.5-flash`, 위치 global, 429·503 재시도 3회 → 대체 모델, 호출 1회 60초 제한 | 확정 |
| 웹 검색 | Gemini의 Google 검색 근거 (grounding) | 탐색 에이전트 3개에만 켬 | 확정 |
| 캘린더 | Google Calendar MCP | `calendarmcp.googleapis.com`, OAuth 범위 calendar. 쓰기는 form elicitation(사용자 확인) | 확정 |
| 참가자 데이터 | 직접 만든 참가자 MCP 서버 | 파일(JSON) 기반 | 12-04 제작 |
| 고정 지식 | Skill 파일 | `hondi/skills/meetup-plan/SKILL.md` (모임 진행 규칙) | 12-05 완료 |
| 화면 | 혼디 웹 앱 (FastAPI `server.py` + `web/`) | HTML·CSS·JS, 빌드 도구 없음, NDJSON 스트리밍 | 12-05 완료 |
| 배포 | Cloud Run | asia-northeast3, 최소 인스턴스 0(-Warm이면 1), 공개 + 호출 제한 | adk web판 12-04 배포, 웹 앱판 배포 대기 |
| 비밀 정보 | 로컬 `.secrets/`, 배포 Secret Manager | | 확정 |
| 개발 도구 | Antigravity (바이브 코딩) | | 확정 |
| 선택 | Gemini Enterprise 등록, Agent Runtime | | 미정 |
| 쓰지 않음 | RAG, A2A, 별도 DB, 프런트 프레임워크 | | 확정 |

---

## 3. 아키텍처

```mermaid
flowchart LR
    U[사용자 브라우저] -->|HTTPS| CR

    subgraph CR[Cloud Run: hondi-agent]
        W[ADK 웹 / 혼디 웹 화면]
        R[ADK Runner<br/>세션·이벤트]
        subgraph WF[Workflow: hondi_root]
            P[프로필]
            S[기회 탐색 ×3<br/>병렬]
            M[매칭<br/>라우터]
            A[승인<br/>HITL]
            T[일정 조율<br/>루프 ≤5]
            D[모임 설계<br/>+ Skill]
        end
        PM[참가자 MCP 서버<br/>stdio, 같은 컨테이너]
    end

    W --> R --> WF
    S -->|grounding| G[(Vertex AI Gemini<br/>+ Google 검색)]
    P & M & T & D --> G
    M & T -->|MCP| PM
    T & D -->|MCP, OAuth| CAL[(Google Calendar MCP)]
    CR -.->|토큰 읽기| SM[(Secret Manager)]
```

**정해 둔 것**
- 서비스는 Cloud Run 하나다. 참가자 MCP 서버는 같은 컨테이너 안에서 stdio로 띄운다. 별도 서비스를 만들지 않아 배포가 한 번으로 끝난다.
- Calendar MCP는 Google이 운영하는 원격 MCP다. 혼디는 클라이언트로만 붙는다.
- 상태(세션)는 ADK 기본 세션 서비스(메모리)를 쓴다. 인스턴스가 바뀌면 대화가 사라지지만, 데모 1회 시연에는 문제없다.

---

## 4. 구성 요소별 결정

### 4.1 에이전트: Google ADK 2.16.0

| 하위 에이전트 | ADK 구성 | 모델 호출 | 도구 |
| --- | --- | --- | --- |
| 라우터 | `BaseAgent` (코드): 단계(phase)별 분기, 승인·역할·열린 모임·Google 확인 답 처리 | 0회 | 열린 모임·대기 (`meetings.py`) |
| 프로필 | `LlmAgent` + `output_schema` (Pydantic). 사용자가 고친 조건이 있으면 모델 호출 없이 그대로 씀 | 1회 (고쳤으면 0회) | 없음 |
| 기회 탐색 ×3 | `ParallelAgent` 아래 `LlmAgent` 3개 | 3회 | Google 검색 |
| 정리 | `LlmAgent` + 출력 스키마 + 코드 필터(날짜·지역·출처) | 1회 | 없음 |
| 검색 추천 | `BaseAgent` (코드) | 0회 | 없음 |
| 매칭 | `LlmAgent` + 참가자 MCP. 완화 순서·기준 인원·최대 인원은 MCP 서버 코드 | 1회 | 참가자 MCP |
| 일정 맞추기 | `BaseAgent` (코드, 최대 5번 시도) | 0회 | Calendar MCP (읽기) |
| 모임 설계 | `LlmAgent` + Skill. 시간·초대·진행 순서는 코드가 넣음 | 1~2회 | SKILL.md, Calendar MCP (쓰기) |
| 등록 결과 | `BaseAgent` (코드) | 0회 | 없음 |

**원칙: 판단의 틀은 코드, 틀 안의 선택은 모델**
- 기준 인원(3명), 조건 완화 순서(관심사 → 지역·온라인 → 관심 등록), 최대 반복(5회)은 Python 상수와 분기로 고정한다.
- 모델은 "어떤 관심사가 가까운가", "어떤 후보 시간이 나은가"처럼 그 안의 선택만 한다.
- 캘린더 쓰기 도구는 승인 이벤트가 세션 상태에 기록된 뒤에만 호출된다. 이 검사는 도구 호출 직전 콜백(before_tool)에서 코드로 한다.

**고려했다가 뺀 것**
| 대안 | 빼는 이유 |
| --- | --- |
| 단일 `LlmAgent` + 도구 여러 개 | 조건 완화·루프 횟수를 모델에 맡기면 시연마다 결과가 흔들린다 |
| LangGraph 등 다른 프레임워크 | 캠프 실습이 ADK 기준이고, Gemini Enterprise·Agent Runtime과 붙이기 쉽다 |

### 4.2 모델: Vertex AI Gemini

- **인증**: API 키를 쓰지 않는다. 로컬은 `gcloud auth application-default login`, Cloud Run은 서비스 계정으로 호출한다.
- **기본 모델**: `gemini-3.5-flash` (위치 global). 6단계를 3분 안에 끝내려면 응답 속도가 중요하다.
- **호출 한도**: 12-04 첫 실행에서 429가 났다. `HttpRetryOptions(attempts=3, initial_delay=2, http_status_codes=[429, 503])`로 재시도한다. 탐색 3개는 병렬(`HONDI_PARALLEL=1`)이 기본이고, 한도가 빡빡하면 0으로 차례 실행한다.
- **대체 모델** (`hondi/fallback_model.py`, `FallbackGemini`): 재시도 뒤에도 429·503이면 `HONDI_FALLBACK_MODEL`로 바꿔 다시 부른다. 한 번 바뀌면 2분 동안 모든 단계가 대체 모델을 써서 같은 기다림을 반복하지 않는다. 값이 없으면 5회 재시도만 한다. 프로젝트에서 쓸 수 있는지는 `check_model.py`로 확인한다.
- **제한 시간**: 모델 호출 1회가 60초(`HONDI_CALL_TIMEOUT`)를 넘으면 끊는다. 12-05에 응답 없이 7분 넘게 멈춘 일이 있어 넣었다.
- **느린 호출 동시 요청(hedged request)**: 주 모델이 20초(`HONDI_HEDGE_SEC`) 안에 답하지 않으면 같은 요청을 대체 모델에도 보내 먼저 온 답을 쓰고 나머지는 취소한다. 12-05 로그에서 검색 호출 하나가 60초 멈춰 전체가 90초 걸렸고, 대체 모델은 같은 요청에 3초 만에 답했다. 보통 호출은 8~15초라 추가 호출은 가끔만 생긴다.
- **판단 지점은 코드로**: 일정 맞추기(빈 시간 조회 → 참가자 시간 계산 → 최대 5회 → 후보 2개)는 모델 없이 코드(`hondi/schedule_code.py`)가 한다. 모델을 도구마다 오가게 했을 때 약 60초, 코드로 약 1초다.
- **검색 근거**: 탐색 에이전트 3개에만 Google 검색 도구를 켠다. 출처는 응답의 `groundingMetadata.groundingSupports`에서 코드로 붙인다. 12-05부터 **출처 번호 방식**: 코드가 문장 끝에 `[e1]` 같은 번호를 넣고(위치는 UTF-8 바이트 기준 `end_index`), 정리 모델은 번호만 고르고, 코드가 번호를 제목·주소로 바꾼다. 긴 주소를 모델이 옮겨 적지 않아 빠르고, 출처를 지어낼 수 없다. 제목만 보고 붙이면 "출처 없음"이 뜨는 것을 검증 스크립트(`hondi_search_test.mjs`)로 확인했다.
- **검색 위젯**: `groundingMetadata.searchEntryPoint`의 HTML을 결과 옆에 그대로 보여 준다. 검색 결과는 저장·캐시하지 않는다.

### 4.3 Google Calendar MCP

| 항목 | 내용 |
| --- | --- |
| API | `calendar-json.googleapis.com`, `calendarmcp.googleapis.com` 활성화 |
| OAuth 동의 화면 | 내부 (캠프 Workspace 계정). 안 되면 외부 + 테스트 사용자 |
| OAuth 클라이언트 | 데스크톱 앱, "AI 기반 에이전트에 이 클라이언트 사용" 체크 |
| 범위 | `https://www.googleapis.com/auth/calendar` |
| 로컬 토큰 | `auth.py`가 `hondi/.secrets/`에만 저장. 기존 ADC를 덮어쓰지 않는다 |
| 토큰 전달 | `workspace_auth.py`의 TokenRelay가 MCP 요청에 토큰을 붙인다 |
| 쓰는 동작 | 빈 시간 조회, 반복 일정 생성, 참석자 초대, Meet 링크 추가 |
| 도구 (9개) | list_events, get_event, list_calendars, suggest_time, create_event, update_event, delete_event, respond_to_event, search_events (`docs/calendar_tools_schema.json`) |
| 읽기 | ADK `McpToolset`(`tool_filter=["list_calendars", "suggest_time"]`)로 호출 |
| 쓰기 | `hondi/calendar_write.py`가 HTTP로 직접 호출 (아래) |

**쓰기는 Google 공식 '사용자 확인(form elicitation)' 흐름이 필수다.** ([Google 문서](https://developers.google.com/workspace/guides/mcp-elicitation))
처음에는 `create_event`가 `-32021 MissingRequiredClientCapability`(400)로 거절됐다. Workspace MCP 서버는 연결 상태를 기억하지 않으므로 요청마다 다음을 보내야 한다.

| 위치 | 값 |
| --- | --- |
| `params._meta` | `io.modelcontextprotocol/protocolVersion: 2026-07-28`, `clientInfo`, `clientCapabilities: {"elicitation": {"form": {}}}` |
| 헤더 | `MCP-Protocol-Version: 2026-07-28`, `Mcp-Method: tools/call`, `Mcp-Name: <도구 이름>` (없으면 `-32020 Header mismatch`), `Accept-Language: ko-KR` (미리보기 한국어) |

서버가 `resultType: "input_required"`와 미리보기·선택지(`ALLOW_ONCE`, `ALLOW_TOOL_ALWAYS`, `DENY_ONCE` 등)·`requestState`를 돌려주면, 혼디는 그 미리보기와 선택지를 채팅에 그대로 보여 주고 사용자가 고른 값으로 `requestState` + `inputResponses`를 붙여 다시 요청한다. 혼디가 대신 허용하지 않고, 승인 결과를 저장해 재사용하지 않으며, 거절되면 다시 시도하지 않는다. 설치된 MCP SDK(1.26)와 ADK `McpToolset`은 이 방식을 지원하지 않아 직접 구현했다.

### 4.4 참가자 MCP 서버 (직접 제작)

| 항목 | 내용 |
| --- | --- |
| 구현 | MCP Python SDK (`mcp==1.26.0`), FastMCP 방식 |
| 전송 | stdio (같은 컨테이너에서 ADK가 하위 프로세스로 띄움) |
| 데이터 | `participant_mcp/demo_participants.json` (가상 프로필 26명: 제주 12·서울 5·부산 5·인천 4) + 실제 대기자(대기 목록 파일, 7일 기한) |
| 도구 | `search_participants`, `get_availability`, `register_interest` |
| 쓰기 | `register_interest`만. 로컬 파일, Cloud Run에서는 메모리 (재시작 시 사라짐) |

나중에 실제 서비스가 되면 같은 도구 이름을 유지한 채 Firestore 등 DB로 바꾼다. 에이전트 코드는 그대로 둔다.

### 4.5 Skill

- `hondi/skills/meetup-plan/SKILL.md`: 첫 모임 진행안(90분 다섯 칸), 오픈채팅 모집글(5줄), 공공장소 원칙, 지어내지 않기, 2주 뒤 후속 문장.
- 불러오기: 모임 설계 에이전트가 시작할 때 코드(`load_skill`)가 SKILL.md 본문을 읽어 지시문에 넣는다. 규칙을 바꿀 때 코드 대신 SKILL.md만 고친다. ADK의 Skill 도구 기능은 쓰지 않았다(표준 SKILL.md 형식만 따름).
- RAG를 쓰지 않는 이유: 고정 정보가 한 페이지 분량이고, 최신 정보는 검색 근거가 더 정확하다.

### 4.6 화면

12-05에 **혼디 웹 앱**으로 바꿨다. adk web은 개발용 화면이라 검색 위젯(HTML)을 못 그리고, 공개 배포 시 누구나 캘린더 단계까지 갈 수 있었다.

| 구성 | 내용 |
| --- | --- |
| 서버 | `server.py` (FastAPI + ADK `InMemoryRunner`). `POST /api/session`, `POST /api/message`(NDJSON 스트림: start, step, partial, error, done) |
| 화면 | `web/index.html`, `app.css`(디자인 시스템 토큰), `app.js`. 빌드 도구 없음 |
| 카드 | 프로필, 기회(+검색 위젯 iframe sandbox), 매칭·판단 기록, 승인, 일정 맞추기, 시간 고르기, Google 확인, 진행안·모집글, 결과 |
| 먼저 보여 주기 | 단계가 끝날 때마다 그 단계의 카드를 먼저 그린다 (프로필 약 6초, 기회 약 35초) |
| 호출 제한 | 입장 코드는 12-05 삭제. 검색이 도는 메시지는 접속 주소별 10분 40번·전체 60번, 캘린더 등록 시작(진행·다시)은 주소별 10분 6번·전체 30번. 내 PC(로컬)는 등록 제한 제외. 환경 변수로 조절 |
| 안전 | 모든 글자를 escape, 링크는 http(s)만, Google 요청 상태값(requestState)은 화면으로 보내지 않음 |
| 동시 실행 | 2개까지 (`asyncio.Semaphore(2)`), 단계별 시작 시각을 `[timing]` 로그로 남김 |

### 4.7 배포: Cloud Run

| 설정 | 값 | 이유 |
| --- | --- | --- |
| 리전 | asia-northeast3 | 사용자와 가깝고, 세컨룩에서 쓴 리전 |
| 최소 인스턴스 | 0 | 비용. 발표 직전에만 1로 올려 첫 응답 지연을 없앤다 |
| 최대 인스턴스 | 1 (+ 세션 어피니티) | 대화 상태를 메모리에 두므로 "진행"·확인 답이 같은 인스턴스로 가야 한다 |
| 시간대 | `TZ=Asia/Seoul` + tzdata | 컨테이너 기본은 UTC라 새벽에 날짜가 하루 어긋난다 |
| 비밀 | Secret Manager `hondi-workspace-token` → `/app/.secrets/workspace_token.json`에 마운트 | 토큰을 이미지에 넣지 않는다 |
| 실행 명령 | `uvicorn server:app --proxy-headers` | 12-05부터 웹 앱. (adk web판에서는 `--allow_origins`가 없으면 "Failed to create session" 403이 났다) |
| 메모리 | 1 GiB | MCP 하위 프로세스 포함 |
| 요청 시간 제한 | 300초 | 6단계 실행이 3분까지 걸릴 수 있다 |
| 인증 | 기본 공개 + 호출 제한. `-Private`로 비공개 배포 가능 | 심사위원이 바로 열어 볼 수 있게. 초대는 example.com이라 메일이 나가지 않고, 등록 횟수는 제한으로 묶는다 |
| 서비스 계정 | 전용 계정 `hondi-agent@` | Vertex AI 사용자, Secret Manager 접근자 역할만 |

**12-04 23:57 배포 완료** (adk web판): `https://hondi-agent-s34frcqi6a-du.a.run.app`. 프록시로 열어 캘린더 등록·Meet 링크까지 전체 흐름 성공. 웹 앱판은 같은 서비스 이름으로 다시 배포한다 (로컬에서 전체 흐름 성공, 배포는 대기).

배포는 `deploy.ps1` 한 번으로 한다 (API 켜기 → 실행 계정·권한 → 토큰을 Secret Manager에 올리기 → `gcloud run deploy --source .`). 이미지는 `Dockerfile`(python:3.12-slim, `uvicorn server:app`)로 만들고, `.dockerignore`로 비밀 파일·문서·진단 스크립트를 뺀다.

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1            # 공개 + 호출 제한
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Warm      # 서버를 항상 켜 둠
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Private   # 비공개
gcloud run services proxy hondi-agent --project iceu-706 --region asia-northeast3 --port 8080  # 비공개 상태에서 보기
```

### 4.8 선택: Gemini Enterprise, Agent Runtime

- 배포한 에이전트를 Gemini Enterprise에 등록하면 별도 화면 없이 대화로 쓸 수 있다.
- 걸리는 점: Workspace MCP를 쓰는 에이전트는 사용자별 OAuth 토큰을 실행 중에 받아야 한다(동적 토큰). 이 처리 방법을 확인해야 한다.
- 결정: MVP에서는 하지 않는다. 12-06 배포가 끝나고 시간이 남으면 시도한다.

---

## 5. 저장소 구조 (실제, 12-05 저녁)

```text
hondi/                          # C:\dev\hondi
├── hondi/                      # ADK 에이전트 패키지
│   ├── agent.py                # root_agent: 라우터 → 찾기(discover) / 만들기(create)
│   ├── router.py               # 라우터(코드): 단계별 분기, 승인, 열린 모임 참여, 등록 결과 카드
│   ├── schedule_code.py        # 일정 맞추기(코드, 최대 5번) — 모델 없음
│   ├── scheduling.py           # 시간 고르기 규칙, 진행 순서(룰렛), 등록 도구, 콜백
│   ├── meetings.py             # 열린 모임·참여 대기·초대(보류·수락·거절·기한)·모집 마감
│   ├── grounding.py            # 출처(groundingSupports), 날짜·지역 필터
│   ├── activity.py / geo.py    # 활동 종류·장소 종류, 가운데 동네·가까운 장소
│   ├── calendar_write.py / calendar_auth.py   # Calendar MCP 쓰기(Google 확인 창), 토큰(GE 동적 토큰 우선)
│   ├── ge_view.py              # Gemini Enterprise 화면 정리
│   ├── guards.py / fallback_model.py / clock.py / schemas.py
│   └── skills/meetup-plan/SKILL.md
├── participant_mcp/            # 직접 만든 참가자 MCP 서버 (가상 26명 + 실제 대기자)
├── server.py                   # FastAPI 웹 앱 API (호출 제한, 기기 번호, 모임·대기 API)
├── web/                        # 화면 (같이 할 사람 찾기 / 둘러보기 / 내 모임, 설정)
├── tests/test_rules.py         # 단위 테스트 45개 (네트워크 없음)
├── eval_discover.py            # 앞부분 자동 평가 (10회·예외 경로)
├── deploy.ps1 / deploy_agent_engine.ps1 / ge_auth*.ps1
├── requirements.txt            # google-adk==2.16.0
└── hondi/.env.example          # 값 없이 키 이름만 (.env, client_secret.json, .secrets/ 는 커밋 금지)
```

## 6. 설정과 비밀 정보

| 이름 | 예시 값 | 어디에 |
| --- | --- | --- |
| `GOOGLE_GENAI_USE_VERTEXAI` | `TRUE` | `.env` / Cloud Run 환경 변수 |
| `GOOGLE_CLOUD_PROJECT` | (프로젝트 ID) | `.env` / Cloud Run 환경 변수 |
| `GOOGLE_CLOUD_LOCATION` | (Vertex AI 리전, 12-05 확정) | `.env` / Cloud Run 환경 변수 |
| `HONDI_MODEL` | (기본 모델 ID) | `.env` / Cloud Run 환경 변수 |
| `HONDI_FALLBACK_MODEL` | (대체 모델 ID) | `.env` / Cloud Run 환경 변수 |
| `HONDI_MIN_GROUP` | `3` | `config.py` 기본값 |
| `HONDI_MAX_SCHEDULE_TRIES` | `5` | `config.py` 기본값 |
| OAuth 클라이언트 | `client_secret.json` | 로컬 `hondi/` (커밋 금지) / Secret Manager |
| OAuth 토큰 | `token.json` | 로컬 `hondi/.secrets/` / Secret Manager |

**지킬 것**
- API 키를 쓰지 않는다. Gemini는 ADC로 부른다.
- `.env`, `client_secret.json`, `.secrets/`는 커밋하지 않고 제출 zip에도 넣지 않는다.
- 비밀 값은 메일, 카카오톡, GitHub, 생성형 AI 채팅창 등 인터넷 어디에도 올리지 않는다 (캠프 규칙).
- 제출 zip을 만들기 전에 `git ls-files`와 zip 목록에서 위 세 파일이 없는지 확인한다.

---

## 7. 품질: 테스트와 관측

| 구분 | 방법 | 기준 |
| --- | --- | --- |
| 단위 테스트 | `tests/test_rules.py` 18개 (pytest): 조건 완화 순서·기준 인원·온라인 전환, 출처·지역 밖·지난 일정·무관 필터, 일정 최대 5회·후보 2개, 승인·확정 시간 없는 캘린더 쓰기 차단, 안전·관계없는 요청, 빈 시간 UTC→KST, 빠진 지역·시간 한 번만 되묻기, 2주 뒤 후속 날짜. 라이브러리 없이도 돌아 CI에서 매번 실행 | 12-05 **18/18 통과** |
| 시나리오 테스트 | `eval_discover.py 10`: 데모 문장으로 10회 (캘린더 쓰기 없음) → `docs/eval_results.json` | 8회 이상 끝까지 완료, 3분 이내 |
| 예외 경로 테스트 | `eval_discover.py cases`: 안전 요청, 관계없는 요청, 인원 부족 → `docs/eval_cases.json` | 12-05 **3/3 통과** |
| 수동 확인 | 5번 실패 → 후보 2개 선택, Google 확인 "허용 안함", 등록 실패 → 다시 | 캘린더에 실제로 쓰는 경로라 직접 확인 |
| 로그 | Cloud Logging. 단계별 시작·끝 시간, 도구 호출, 판단 기록 | 개인정보·토큰은 로그에 남기지 않음 |
| 추적 | ADK 웹 이벤트 화면 (로컬) | 시연 때 도구 호출 순서를 보여 줄 수 있음 |

---

## 8. 비용

| 항목 | 예상 | 관리 |
| --- | --- | --- |
| Cloud Run | 최소 인스턴스 0이면 사용한 시간만 | 발표 후 서비스 삭제 또는 비공개 |
| Vertex AI Gemini | 시나리오 1회당 호출 약 10~15회 | 테스트 횟수를 정해 두고 실행 |
| Google 검색 근거 | 시나리오 1회당 3회 | 탐색 단계에만 켬 |
| Secret Manager | 비밀 2개 | 발표 후 정리 |
| 공통 | | 프로젝트 예산 알림 설정 |

정확한 단가는 캠프 프로젝트 결제 화면에서 확인한다 (미정).

---

## 9. 쓰지 않는 기술과 이유

| 기술 | 이유 |
| --- | --- |
| RAG (벡터 DB) | 최신 행사·장소는 검색 근거가 더 정확하다. 고정 정보는 Skill 한 장이면 된다 |
| A2A | 하위 에이전트가 모두 한 Workflow 안에 있다. 다른 서비스의 에이전트와 연결할 때 다시 검토한다 |
| 별도 DB (Firestore, Cloud SQL) | 참가자는 가상 데이터, 일정은 Google 캘린더에 있다. 저장할 사용자 데이터가 없다 |
| 프런트 프레임워크 (React, Next.js) | 3일 일정에서 빌드·배포 설정이 늘어난다 |
| 크롤링 | 캠프 규칙과 약관상 금지. 검색 근거만 쓴다 |
| 카카오톡 연동 | MVP 범위 밖. 확장 계획(카카오 PlayMCP)으로 발표에서 설명한다 |

---

## 10. 일정

| 날짜 | 기술 작업 |
| --- | --- |
| 12-04 (금) 밤 | Calendar API 활성화, OAuth 설정, `auth.py`·`list_calendar_tools.py` 실행, ADK 뼈대, 참가자 MCP 서버 |
| 12-05 (토) | 모델 ID 확정, 매칭 라우터·일정 루프·승인 차단 콜백, Calendar 일정 생성 연결, 1차 점검 시연 |
| 12-06 (일) | Skill, (선택) 혼디 웹 화면, Cloud Run 배포, 시나리오 10회 테스트, 시연 영상 |
| 12-07 (월) | 코드 zip(비밀 파일 제외 확인), 발표 |

---

## 11. 위험과 대응

| 위험 | 가능성 | 대응 |
| --- | --- | --- |
| 캠프 계정에서 OAuth 동의 화면 "내부"가 막힌다 | 중 | 외부 + 테스트 사용자로 바꾼다. 그래도 막히면 참가자 MCP의 가상 캘린더로 대신한다 |
| Calendar MCP 도구가 반복 일정·Meet 링크를 지원하지 않는다 | 중 | 도구 목록을 보고 단일 일정 4개 생성으로 대신하거나, Meet 링크를 빼고 설명한다 |
| Cloud Run에서 OAuth 토큰 갱신이 안 된다 | 중 | 발표 전에 토큰을 새로 받아 Secret Manager 새 버전으로 올린다 |
| 메모리 세션이 인스턴스 재시작으로 사라진다 | 하 | 최대 인스턴스 1 + 세션 어피니티. 발표 직전에만 최소 인스턴스 1 |
| ADK 버전 차이로 예제가 안 맞는다 | 중 | `google-adk==2.16.0` 고정. Agent Runtime 배포 스크립트도 로컬 버전에 맞춘다 |
| 모델 호출 한도 초과 | 중 | 대체 모델 자동 전환, 시연 영상 미리 녹화 |

---

## 12. 미정 사항

- [x] Gemini 모델 `gemini-3.5-flash`, 위치 global (대체 모델 대신 자동 재시도)
- [x] Calendar MCP 도구 9개와 인자 확인, 쓰기는 form elicitation으로 해결
- [x] Cloud Run 토큰: refresh token이 든 토큰 파일을 Secret Manager에 두고 마운트, 갱신은 메모리에서 (TokenRelay)
- [ ] 혼디 웹 화면을 만들지 여부 (12-05 점검 뒤)
- [ ] Gemini Enterprise 등록 시 동적 토큰 처리 방법
- [ ] 캠프 프로젝트의 비용 단가와 예산 알림 금액
