# 혼디 (Hondi)

> **모임이 없으면 만들고, 이미 있으면 이어 준다. 같은 모임을 두 번 만들지 않는다.**
> 관심사 모임 에이전트 · Google ADK 멀티 에이전트 · 첫 시범 지역 제주
> Google Cloud AI Agent Master Camp (제주) 개인 프로젝트

**문제:** 사람이 적은 지역의 문제는 사람이 없는 게 아니라 흩어져 있는 것이다. 같은 관심사의 사람이 각자 모임을 만들면 어느 쪽도 인원이 차지 않아 모두 사라진다.

**해결:** 한 문장을 입력하면 에이전트들이 기존 모임·행사를 찾고, 비슷한 사람을 모으고, 일정을 맞춰 Google 캘린더에 첫 모임을 등록한다. 같은 조건의 모임이 이미 열려 있으면 새로 만들지 않고 그 모임으로 이어 준다.

| 핵심 숫자 | 결과 |
| --- | --- |
| 자동 시나리오 10회 | **10/10 성공**, 중앙값 **42.7초** (최대 52.3초, 목표 3분) |
| 출처 없는 정보 / 승인 없는 캘린더 쓰기 | **0건 / 0건** |
| 단위 테스트 (코드로 지키는 규칙) | **49/49 통과** |

배포: Cloud Run(웹 앱, 서울) + Agent Runtime(Gemini Enterprise, us-central1). 측정 원본은 [docs/혼디_측정결과.md](docs/혼디_측정결과.md)에 있다.

### 5분 안에 확인하는 법

| 확인할 것 | 방법 | 기대 결과 |
| --- | --- | --- |
| 코드 규칙이 지켜지는가 | `python -m pytest -q` (네트워크·키 없이 실행, `pytest.ini`가 `tests/`만 돌린다) | `49 passed` |
| 문법 오류가 없는가 | `python -m compileall -q .` · `node --check web/app.js` | 출력 없음 |
| 에이전트 구성 | `hondi/agent.py`(에이전트 정의) → `hondi/router.py`(단계별 분기) → `hondi/meetings.py`(같은 모임 확인) 순서로 읽는다 | 아래 [B](#b-에이전트-설계) 표와 같은 구조 |
| 측정 수치의 근거 | `docs/eval_results.json`(원자료), `docs/혼디_측정결과.md`(정리) | 10/10, 42.7초, 0건 |
| 비밀 정보가 없는가 | 저장소·제출 zip에 `.env`, `client_secret*.json`, `.secrets/`가 없다 | CI가 매번 검사 |

### 심사 요약: 평가 항목별 근거

> 이 표만 읽어도 평가 항목마다 무엇을 했고 어디서 확인하는지 알 수 있게 정리했다. 숫자는 모두 저장소 안의 테스트·측정 파일로 다시 확인할 수 있다.

| 평가 항목 (배점) | 혼디의 답 | 확인할 곳 |
| --- | --- | --- |
| A-1 문제 정의의 명확성 (20) | 제주로 돌아온 2030 청년이 매주 함께 공부할 사람을 찾지 못한다. 본인 경험 + 통계 3개 + 직접 조사 | [A](#a-문제-정의), `docs/혼디_기획서.docx` 3장 |
| A-2 문제 정의의 독창성 (20) | 사람이 적은 곳의 문제는 사람이 없는 게 아니라 흩어져 있는 것. 모임을 늘리지 않고 한 모임으로 모은다 (중복 모임을 코드로 막음) | [A](#a-문제-정의), `hondi/meetings.py` `find_open` |
| B. 에이전트 설계 (20) | 라우터 + 찾기·만들기 두 흐름. 판단 지점 3곳(조건 완화, 같은 모임 확인, 일정 조율)에서 스스로 다음 수를 고른다. 틀은 코드, 선택은 모델 | [B](#b-에이전트-설계), `hondi/agent.py`, `hondi/router.py` |
| C. 기술 선택 적합성 (10) | ADK 병렬·순차·커스텀 에이전트, Google 검색 그라운딩, Calendar MCP, 직접 만든 참가자 MCP, Agent Skill. RAG·A2A는 안 쓴 이유를 밝힘 | [C](#c-기술-선택과-이유) |
| D. 동작·배포 (10) | Cloud Run 공개 배포 + Gemini Enterprise 등록. 자동 시나리오 10/10, 단위 테스트 49/49, GitHub Actions CI | [D](#d-동작배포), `tests/`, `.github/workflows/ci.yml` |
| E. 결과 전달 (15) | 완료 화면 "혼디가 대신한 일"이 이번 요청의 실제 값(검색 수·에이전트 수·사람 수·등록 횟수·걸린 시간)을 보여 준다. 시연 영상 1분 53초 (실제 배포 화면) | [E](#e-결과), `web/app.js` `workCard` |
| F. 개인 이해·기여도 (5) | 기획, 에이전트 설계, 코드, MCP 서버, 웹 화면, 배포, 측정을 혼자 했다. 직접 내린 결정과 이유는 [아래 표](#직접-내린-설계-결정과-이유) | 저장소 전체 |

![처리 흐름](docs/혼디_처리흐름.png)

---

## A. 문제 정의

| 항목 | 내용 |
| --- | --- |
| 사용자 | 관심사가 있어도 주변에서 함께할 사람을 못 찾는 사람: 사람이 적은 지역의 청년, 이주·U턴한 사람, 조직의 신입 (시범: 제주 2030) |
| 불편함 | ① 같이 할 사람을 찾을 곳이 없다 ② 모여도 일정 맞추기에서 멈춘다 ③ 같은 관심사 모임이 여러 개로 갈라져 모두 사라진다 |
| 관점 | 기존 서비스는 "모임을 더 많이 만드는 것"을 돕는다. 혼디는 사람이 적은 곳에서는 **모임 수가 아니라 한 모임에 모이는 것**이 중요하다고 보고, 중복 모임을 코드로 막는다 |

## B. 에이전트 설계

### 왜 에이전트인가

모임 하나를 만드는 일은 정해진 순서대로 끝나지 않는다. 앞 단계의 결과가 다음 행동을 바꾸고, 마지막에는 실제 캘린더를 바꾼다. 그래서 답만 주는 챗봇이나 순서만 도는 자동화로는 끝까지 할 수 없다.

| 필요한 일 | 챗봇·검색으로는 | 혼디 에이전트는 |
| --- | --- | --- |
| 상황 보고 다음 수 고르기 | 사람이 2명뿐이면 "더 찾아보세요"에서 끝난다 | 관심사 → 지역(먼 사람은 온라인) → 참여 대기 순으로 스스로 넓히고 이유를 남긴다 |
| 여러 사람의 상태 기억 | 대화가 끝나면 잊는다 | 열린 모임·대기 목록을 기억해 같은 조건의 다음 사람을 그 모임으로 잇는다 |
| 실제로 행동하기 | 일정을 알려 줄 뿐이다 | Calendar MCP로 빈 시간을 읽고 4주 반복 일정과 Meet 링크를 직접 만든다 |
| 최신 정보와 근거 | 학습한 지식으로 지어낼 수 있다 | Google 검색 근거로 찾고, 출처 없는 결과·지난 일정은 코드가 뺀다 |
| 되돌리기 어려운 일 | 자동화는 묻지 않고 실행한다 | 혼디 승인과 Google 확인 창, 두 번 확인한 뒤에만 쓴다 |

사용자가 하는 일은 **문장 하나와 확인 두 번**이다. 나머지는 아래 에이전트들이 나눠 맡는다.

### 구조

```mermaid
flowchart LR
  U[사용자] --> R{HondiRouter<br/>phase로 분기}
  R -->|새 요청| P
  R -->|진행| SC
  R -->|같은 조건 열린 모임| J[참여 신청<br/>meetings.py]
  R -->|안전 요청| X[바로 거절]
  subgraph discover
    P[profile] --> E[explore ×3<br/>Google 검색] --> O[organize<br/>+ 코드 필터] --> S[search_suggestions] --> M[matching<br/>참가자 MCP]
  end
  subgraph create
    SC[schedule<br/>코드] --> MT[meeting<br/>SKILL.md] --> CR[calendar_report<br/>코드]
  end
  SC -. 빈 시간 .-> CAL[(Google Calendar MCP)]
  MT -. create_event + 사용자 확인 .-> CAL
  CR --> OM[(열린 모임·대기<br/>초대: 수락해야 확정)]
  OM -.-> R
```

| 에이전트 | 종류 | 역할 | 도구 | 코드 |
| --- | --- | --- | --- | --- |
| HondiRouter | 코드 | 단계(phase)별 분기: 새 요청, 승인, 열린 모임 참여, 안전 거절 | `meetings.py` | `hondi/router.py` |
| profile | 모델 | 문장에서 관심사·지역·시간 추출 | (설정 화면 값 우선) | `hondi/agent.py` |
| explore_meetups / events / places | 모델 ×3 | 정기 모임·행사·장소를 **병렬**로 검색 | Google Search 그라운딩 | `hondi/agent.py` |
| organize | 모델 | 분류 + 코드 필터(출처·날짜·지역) | `grounding.py` | `hondi/agent.py`, `hondi/grounding.py` |
| search_suggestions | 코드 | Google 검색 추천 위젯 표시 (약관) | - | `hondi/router.py` |
| matching | 모델 | 조건 완화 2단계로 4명 모으기, 판단 기록 3줄 | 참가자 MCP `find_group` | `hondi/agent.py`, `participant_mcp/server.py` |
| schedule | 코드 | 내 빈 시간 × 참가자 시간, 최대 5번 시도 | Calendar MCP (읽기) | `hondi/schedule_code.py` |
| meeting | 모델 | 진행안·모집글 작성, 캘린더 등록 | SKILL.md, Calendar MCP (쓰기) | `hondi/agent.py`, `hondi/skills/meetup-plan/SKILL.md` |
| calendar_report | 코드 | 실제 응답으로 결과 카드, 열린 모임으로 기록 | `meetings.py` | `hondi/router.py` |

### 모델이 아니라 코드가 지키는 것

틀리면 안 되는 판단은 모델에 맡기지 않는다.

| 규칙 | 코드 |
| --- | --- |
| **같은 모임을 두 번 만들지 않기**: 관심사·도시·시간대가 같은 열린 모임을 찾아 참여 신청으로 연결 | `meetings.py` `find_open`, `join` |
| 참여 신청은 모임장이 수락해야 확정 (24시간 무응답이면 만료). Gemini Enterprise는 수락 화면이 없어 신청 즉시 확정 | `meetings.py` `join`, `decide` |
| 남은 자리는 먼저 기다린 순서로 초대, 수락해야 확정, 24시간 무응답이면 다음 사람 | `meetings.py` `register`, `invite_waiters`, `sweep` |
| 대기 7일 만료, 모임 마감, 최소 인원 미달 시 모집 재개 | `meetings.py` `sweep`, `add_wait` |
| 모델이 참가자 도구를 부르지 않으면 코드가 직접 부른다 (안전장치) | `scheduling.py` `finish_matching` |
| 출처는 검색 근거 번호(`[e1]`)로만, 출처 없음·지난 일정·지역 밖은 제외 | `grounding.py` |
| 승인·확정 시간 없이는 캘린더에 쓰지 않는다. Google 확인 창은 대신 누르지 않는다 | `scheduling.py`, `calendar_write.py` |
| 연락처·집 주소 요청 거절, 관계없는 요청 안내, 빠진 값 한 번만 되묻기 | `guards.py` |
| 모임 안 신고·모임장 내보내기, 서로 다른 2명에게 신고되면 참여 신청·열린 모임 안내·대기 초대·매칭에서 제외 (화면에는 기기 번호 대신 모임별 사람 번호만) | `meetings.py` |
| 진행자는 회차마다 돌아가며 (늦게 온 사람도 남은 회차에) | `meetings.py` |

## C. 기술 선택과 이유

| 기술 | 왜 |
| --- | --- |
| Google ADK (Sequential·Parallel·Custom Agent) | 탐색은 병렬로 빠르게, 승인·일정·등록은 순서대로. 분기는 코드 에이전트(Router)가 맡아 흐름을 예측 가능하게 |
| Google Search 그라운딩 | 모임·행사 정보에 출처를 붙이기 위해. 결과는 저장·캐시하지 않고 검색 추천을 함께 표시 |
| 참가자 MCP (자체 서버) | 참가자 데이터를 에이전트와 분리. 지금은 데모 26명, 실제 DB로 바꿔도 에이전트 코드는 그대로 |
| Google Calendar MCP (Workspace) | 빈 시간 읽기와 등록을 공식 도구로. 쓰기는 사용자 확인 창을 거친다 |
| Agent Skill (`SKILL.md`) | 진행안·모집글 형식을 프롬프트가 아닌 파일로 관리 |
| 일부를 모델 대신 코드로 | 일정 계산, 중복 판단, 초대 순서는 매번 같은 답이 나와야 해서 |
| Vertex AI Gemini (`gemini-3.5-flash`) | 프로필·탐색·정리·매칭·모임 설계를 맡는 모델. API 키 없이 프로젝트 인증으로 호출 |
| 대체 모델 (`fallback_model.py`) | 429·503이면 다른 모델(`gemini-3.5-flash-lite`)로, 1회 60초 제한 |
| 쓰지 않은 것: RAG, A2A | 최신 행사·장소는 검색 근거가 더 정확하고, 고정 규칙은 양이 적어 Skill 파일로 충분하다. 에이전트가 모두 한 앱 안에 있어 A2A는 필요 없다 |

## D. 동작·배포

| 대상 | 구성 |
| --- | --- |
| 웹 앱 | Cloud Run (서울), FastAPI + HTML·CSS·JS. 캘린더 토큰은 Secret Manager, 호출 제한(접속 주소별·전체) |
| Gemini Enterprise | Agent Runtime (us-central1). 쓰는 사람 본인 캘린더에 등록 |
| CI | GitHub Actions: 비밀 파일 커밋 검사, 문법 검사, 단위 테스트 |
| 인증 | API 키 없음. Gemini는 프로젝트 인증(ADC), 캘린더 토큰은 Secret Manager |

## E. 결과

| 지표 | 목표 | 결과 |
| --- | --- | --- |
| 자동 시나리오 (`eval_discover.py 10`) | 10회 중 8회 이상 | **10/10** |
| 앞부분 시간 | 3분 이내 | **중앙값 42.7초** (최대 52.3초), 승인 뒤 약 8초 |
| 출처 없는 기회 / 승인 없는 캘린더 쓰기 | 0건 | **0건 / 0건** |
| 검색 추천 표시 | 매번 | **10/10** |
| 예외 경로 (`eval_discover.py cases`) | 모두 통과 | **4/4** (안전 요청, 관계없는 요청, 빠진 값, 인원 부족) |
| 단위 테스트 (`tests/`) | 모두 통과 | **49/49** |
| 중복 모임 화면 확인 | 두 번째 사람은 새 모임 대신 참여 신청 | **통과** (12-05, PC·모바일 동시) |
| Gemini Enterprise | 대화로 사용 | 검색 → 매칭 → 승인 → 일정 → 본인 캘린더 등록까지 동작 |

**결과를 화면으로 전달하기.** 모임이 만들어지면 요약 창(첫 모임 날짜·인원·장소·4주 일정)이 뜨고, 이어서 "혼디가 대신한 일" 카드가 이번 요청에서 실제로 센 값을 보여 준다. Google 검색 수, 함께 일한 에이전트 수, 모은 사람 수, 캘린더 등록 횟수, 혼디가 일한 시간이다(배포 화면 예: 검색 6번, 사람 4명, 40~99초). 옆에는 "혼자 했다면"과 "혼디와 함께"를 나란히 놓아 사용자가 한 일이 문장 하나와 확인 두 번뿐임을 보여 준다.

## 시연 흐름

1. 입력: "이번 AI 캠프 끝나도 에이전트와 바이브 코딩 공부를 계속하고 싶은데 제주엔 같이 할 사람이 없어요. 제주시, 평일 저녁 돼요."
2. 프로필 → 기회 탐색(병렬 3개) → 정리 → 매칭(4명)
3. **같은 모임 확인**: 같은 조건의 열린 모임이 있으면 참여 신청(새 모임 0개), 모임장이 수락하면 확정
4. 없으면 승인 → 일정 맞추기 → 진행안·모집글 → Google 확인 창 → 캘린더 등록(매주 4회, Meet 링크, 메일 발송 없음)
5. 열린 모임으로 기록, 남은 자리는 먼저 기다린 사람에게 초대
6. 다른 사람이 같은 조건으로 찾으면 3번으로 이어진다

시연 녹화용으로 주소 끝에 `?demo=1`을 붙이면 입력창을 누를 때 1번 문장이 자동으로 써진다. 예전 화면은 `?theme=classic`으로 볼 수 있다.

---

## 부록

### 폴더

| 경로 | 내용 |
| --- | --- |
| `hondi/agent.py` | 에이전트 구성 (루트 `root_agent`) |
| `hondi/router.py` | 단계별 분기, 결과 카드, 검색 추천 |
| `hondi/meetings.py` | 열린 모임·참여 신청·대기·초대·마감 |
| `hondi/schedule_code.py`, `scheduling.py` | 일정 맞추기, 매칭 안전장치, 캘린더 쓰기 |
| `hondi/calendar_write.py` | 캘린더 쓰기의 사용자 확인 흐름 |
| `hondi/grounding.py`, `guards.py`, `fallback_model.py`, `schemas.py`, `clock.py`, `geo.py` | 출처 필터, 예외 경로, 대체 모델, 출력 형식, 한국 시간, 지역 좌표 |
| `hondi/skills/meetup-plan/SKILL.md` | 첫 모임 진행안·모집글 규칙 |
| `participant_mcp/` | 참가자 MCP 서버 (데모 26명: 제주 12·서울 5·부산 5·인천 4, 실제 개인정보 없음) |
| `server.py`, `web/` | 웹 앱 |
| `tests/`, `eval_discover.py` | 단위 테스트, 시나리오·예외 경로 자동 테스트 |
| `auth.py`, `workspace_auth.py` | Calendar OAuth 로그인과 토큰 전달 (토큰은 `.secrets/`) |
| `Dockerfile`, `deploy.ps1` | Cloud Run 배포 |
| `hondi/calendar_auth.py`, `hondi/ge_view.py`, `deploy_agent_engine.ps1`, `ge_auth.ps1` | Gemini Enterprise 배포와 사용자 토큰 처리 |
| `docs/` | 기획서, PRD, Tech Stack PRD, 디자인 시스템 PRD, 처리 흐름, 측정 결과, 포트폴리오(국·영문) |
| `check_model.py`, `list_calendar_tools.py`, `dump_calendar_schemas.py`, `test_calendar_raw.py`, `test_create_event.py`, `calendar_check/` | 개발 초기 연결 확인용 스크립트 (실제 계정이 필요해 테스트·CI에서 제외) |
| `pytest.ini` | 테스트는 `tests/`만 실행 (위 연결 확인용 스크립트가 실수로 돌지 않게) |

### 로컬 실행 (Windows PowerShell)

```powershell
uv venv --python 3.12
uv pip install -r requirements.txt
copy hondi\.env.example hondi\.env    # 프로젝트 ID, 대체 모델 등을 채운다
gcloud auth application-default login  # Gemini (API 키 없음)
uv run python auth.py                  # Calendar OAuth (client_secret.json 필요, 커밋 금지)
uv run uvicorn server:app --port 8080  # http://localhost:8080
```

### 테스트

```powershell
uv run --with pytest pytest -q            # 단위 테스트 49개 (네트워크 없음, tests/만)
uv run python eval_discover.py 10         # 앞부분 10회 (캘린더 쓰기 없음)
uv run python eval_discover.py cases      # 예외 경로 4가지
```

### 배포

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Warm          # Cloud Run, 서버를 항상 켜 둠 (시연 기간)
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Private       # 비공개
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Warm -NoGuests # 캘린더 사용 한도에 걸렸을 때: 참석자 없이 등록
powershell -ExecutionPolicy Bypass -File .\deploy_agent_engine.ps1   # Agent Runtime (Gemini Enterprise)
```

### 직접 내린 설계 결정과 이유

| 결정 | 이유 |
| --- | --- |
| 같은 모임 확인은 모델이 아니라 코드(`meetings.py`) | 모델에 맡겼을 때 인원 판단이 3명, 4명으로 흔들렸다. 같은 입력에는 같은 답이 나와야 한다 |
| 일정 맞추기를 코드로 (`schedule_code.py`) | 승인 뒤 시간이 약 80초에서 약 8초로 줄었다. 5번 안에 못 맞추면 후보 2개를 보여 준다 |
| 캘린더 쓰기 전 확인 두 번 | 되돌리기 어려운 일이라 혼디 승인 + Google 확인 창을 모두 거친다. 400 오류의 원인이 사용자 확인(elicitation)인 것을 찾아 흐름을 직접 구현했다 |
| 초대 메일을 보내지 않음 | 시연 참가자는 가상 프로필(`@example.com`)이라 실제 사람에게 연락하지 않는다 |
| 입장 코드 대신 호출 제한 | 누구나 바로 열어 볼 수 있게 공개하고, 남용은 접속 주소별·전체 제한으로 막는다 |

코드는 AI 코딩 도구와 함께 썼고, 위 결정과 구조는 직접 정하고 설명할 수 있다.

### 한계와 다음 단계

| 지금 | 다음 |
| --- | --- |
| 참가자는 데모 26명 (실제 개인정보 없음) | 제주 시범: 동의받은 실제 참가자, 관심사·가능 시간만 받음 |
| 열린 모임·대기는 서버 메모리 (재시작하면 사라져서 시연 기간엔 서버를 켜 둠) | 데이터베이스로 옮김 |
| Gemini Enterprise에는 모임장 수락 화면이 없어 신청 즉시 확정 | 수락 흐름을 대화형으로 추가 |
| 시연 계정이 Google 캘린더 사용 한도(외부 초대 수)에 걸릴 수 있음 | `deploy.ps1 -NoGuests`: 참석자 없이 모임장 일정만 등록, 인원은 혼디 안에서 그대로 셈 |

### 검증 기록 (2026-12-07, 제출 직전)

| 항목 | 결과 |
| --- | --- |
| 단위 테스트 `pytest -q` | 49 passed |
| 문법 `compileall`, `node --check web/app.js` | 오류 없음 |
| 비밀 패턴 검사 (API 키, OAuth 비밀, 개인 키, 토큰) | 0건 |
| 제출 zip에서 제외 | `.env`, `client_secret.json`, `.secrets/`, `.venv/`, 캐시, 세션 DB |

### 보안과 약관

- API 키를 쓰지 않는다. `.env`, `client_secret.json`, `.secrets/`는 커밋·제출 zip에 넣지 않는다 (CI가 검사).
- Google 검색 결과는 저장·캐시하지 않고 검색 추천을 함께 보여 준다. 크롤링하지 않는다.
- 참가자는 데모 데이터이며 화면에 "데모 참가자"로 표시한다. 초대는 `@example.com` 주소로만 하고 메일을 보내지 않는다.
