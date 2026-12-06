# 혼디가 '모델이 아니라 코드로' 지키는 규칙들의 단위 테스트 (Tech Stack PRD 7절)
# 실행: uv run --with pytest pytest -q
import asyncio
import datetime

from conftest import Ctx, load

sched = load("hondi.scheduling", "hondi/scheduling.py")
guards = load("hondi.guards", "hondi/guards.py")
grounding = load("hondi.grounding", "hondi/grounding.py")
participants = load("participant_server", "participant_mcp/server.py")
schedule_code = load("hondi.schedule_code", "hondi/schedule_code.py")

DEMO_INTERESTS = ["AI 에이전트", "바이브 코딩"]


# ── F-03 조건 완화: 순서와 기준 인원은 코드가 정한다 ─────────────
def test_demo_relaxes_in_fixed_order_to_four_people():
    g = participants.find_group(DEMO_INTERESTS, [], ["평일 저녁"])
    assert g["enough"] is True
    assert g["count_including_user"] >= g["min_size"] == 3
    assert [d["level"] for d in g["decisions"]] == list(range(g["level"] + 1))  # 0 → 1 → 2 순서, 건너뛰지 않음
    assert all(m["demo"] for m in g["members"])  # 화면에 '데모 참가자' 표시


def test_related_interests_from_code_are_always_added():
    g = participants.find_group(["AI 에이전트"], [], ["평일 저녁"])  # 모델이 가까운 관심사를 하나도 안 줘도
    assert "개발 스터디" in g["decisions"][1]["observed"]


def test_not_enough_people_goes_to_interest_registration():
    g = participants.find_group(["가야금"], ["국악"], ["평일 저녁"])
    assert g["enough"] is False and g["level"] == 3
    assert g["decisions"][-1]["action"].endswith("관심 등록")


def test_pair_activities_need_only_two():
    g = participants.find_group(["배드민턴"], [], ["평일 저녁"])
    assert g["min_size"] == 2 and g["enough"] is True and g["count_including_user"] >= 2   # 제갈량·조운
    assert g["level"] == 0   # 같은 관심사·같은 지역에서 바로 확정, 조건을 넓히지 않음
    assert participants.min_group(["AI 에이전트", "바이브 코딩"]) == 3


def test_offline_activities_never_join_online():
    g = participants.find_group(["오름 트레킹"], [], ["주말 오전"])
    assert g["offline_only"] is True
    assert all(m["mode"] != "온라인" for m in g["members"])


def test_badminton_venue_must_be_a_gym():
    act = load("hondi.activity", "hondi/activity.py")
    assert act.activity_kind(["배드민턴"]) == "운동"
    assert act.fit_location("운동", "제주 청년다락") == "제주시 체육관·배드민턴장 같은 운동 시설 (장소 확정 전)"
    assert act.fit_location("공부", "부산 OO 스터디카페", "부산") == "부산 OO 스터디카페"     # 카페도 첫 모임 장소로 됨
    assert act.fit_location("이야기", "CGV 서면", "부산") == "CGV 서면"
    assert act.fit_location("이야기", "서면 OO 호프", "부산") == "부산 영화관·카페·북카페·도서관 (장소 확정 전)"  # 술집은 안 됨
    assert act.fit_location("운동", "OO 카페", "인천 부평구").startswith("인천 부평구 ")
    assert "확정 전" in act.fit_location("운동", "제주청년센터 청년다락")   # 배드민턴을 청년 공간에서 하지 않게
    # 러닝은 체육관이 아니라 공원·강변 코스
    assert act.fit_location("운동", "제주시 한라체육관", "제주시", ["러닝"]).endswith("러닝 코스 (장소 확정 전)")
    assert act.fit_location("운동", "탑동 해변공원", "제주시", ["러닝"]) == "탑동 해변공원"
    assert act.fit_location("운동", "OO 배드민턴장", "제주시", ["풋살"]).startswith("제주시 풋살장")
    assert act.venue_for("운동", ["배드민턴"])[0].startswith("체육관")
    assert act.fit_location("운동", "제주시 한라체육관") == "제주시 한라체육관"
    assert act.fit_location("공부", "제주 청년다락") == "제주 청년다락"
    assert act.online_ok("운동") is False and act.online_ok("공부") is True


def test_remote_members_join_online():
    g = participants.find_group(DEMO_INTERESTS, [], ["평일 저녁"])
    for m in g["members"]:
        if "읍" in m["region"] or "면" in m["region"]:
            assert m["mode"] == "온라인"


# ── F-02 정리: 출처 없음·제주 밖·지난 일정·무관은 코드가 뺀다 ─────────
def test_filter_drops_unsourced_outside_past_and_unrelated():
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    ok = {"title": "제주 AI 밋업", "kind": "행사", "source_id": "e1", "in_jeju": True, "date": tomorrow}
    ctx = Ctx({
        "sources_events": [{"id": "e1", "title": "jeju.go.kr", "url": "https://jeju.go.kr/a"}],
        "opportunities": {"judgement": "정기 모임이 많아요", "items": [
            ok,
            {**ok, "title": "출처 없음", "source_id": "e9"},
            {**ok, "title": "서울 행사", "in_jeju": False},
            {**ok, "title": "지난 행사", "date": yesterday},
            {**ok, "title": "무관", "kind": "무관"},
        ]},
    })
    grounding.filter_opportunities(ctx)
    data = ctx.state["opportunities"]
    assert [it["title"] for it in data["items"]] == ["제주 AI 밋업"]
    assert data["items"][0]["source_url"] == "https://jeju.go.kr/a"  # 주소는 코드가 번호로 찾아 붙인다
    assert data["dropped"] == {"출처 없음": 1, "제주 밖": 1, "지난 일정": 1, "무관": 1}
    assert data["regular_meetup_count"] == 0
    assert "찾지 못했어요" in data["judgement"]  # 모델의 판단 문장을 코드가 고친다


# ── F-04 일정: 최대 5번, 실패하면 가까운 후보 2개 ─────────────────
MEMBERS = [
    {"display_name": "가", "fitting_slots": ["수 19:00-22:00", "목 19:00-22:00"]},
    {"display_name": "나", "fitting_slots": ["수 19:00-22:00"]},
    {"display_name": "다", "fitting_slots": ["목 19:00-22:00"]},
]


def test_pick_slot_finds_common_time():
    ctx = Ctx({"group": {"members": MEMBERS[:2]}})
    r = sched.pick_slot(["2026-12-07T18:00:00|2026-12-07T22:00:00", "2026-12-09T18:00:00|2026-12-09T22:00:00"], ctx)
    assert r["ok"] and r["weekday"] == "수" and r["start"].endswith("19:00:00")
    assert ctx.state["schedule"] == r


def test_pick_slot_tries_at_most_five_and_offers_two_nearest():
    wins = [f"2026-12-{d:02d}T18:00:00|2026-12-{d:02d}T22:00:00" for d in (7, 8, 9, 10, 11, 14, 15)]
    r = sched.pick_slot(wins, Ctx({"group": {"members": MEMBERS}}))
    assert r["ok"] is False
    assert len(r["attempts"]) == sched.MAX_TRIES == 5
    c = r["candidates"]
    assert len(c) == 2 and c[0]["start"][:10] != c[1]["start"][:10]
    assert all(len(x["misfit"]) == 1 for x in c)  # 안 되는 사람이 가장 적은 시간


def test_user_choice_becomes_confirmed_schedule():
    r = sched.pick_slot(["2026-12-09T18:00:00|2026-12-09T22:00:00"], Ctx({"group": {"members": MEMBERS}}))
    picked = sched.schedule_from_candidate(r, r["candidates"][0])
    assert picked["ok"] and picked["chosen_by_user"]
    assert picked["attempts"][-1]["try"] == "선택"


def test_follow_up_is_two_weeks_after_first_meeting():
    assert sched.follow_up_date("2026-12-09T19:00:00") == "2026-12-23 (수)"
    ev = sched.calendar_event_from_result({"htmlLink": "https://calendar.google.com/e"}, {"startTime": "2026-12-09T19:00:00"})
    assert ev["follow_up"] == "2026-12-23 (수)"


def test_calendar_link_opens_with_owner_account():
    link = "https://www.google.com/calendar/event?eid=abc"
    assert sched.with_account(link, "me@x.kr") == link + "&authuser=me%40x.kr"
    assert sched.with_account(link, "") == link


# ── 캘린더 쓰기 안전장치: 승인·확정 시간 없이는 절대 쓰지 않는다 ─────────
def test_calendar_write_blocked_without_approval():
    ctx = Ctx({"approved": False, "schedule": {"ok": True, "start": "x", "end": "y"}})
    r = asyncio.run(sched.create_meeting_event("t", "l", "d", ctx))
    assert "error" in r and ctx.state["calendar_event"]["ok"] is False


def test_calendar_write_blocked_without_confirmed_time():
    ctx = Ctx({"approved": True, "schedule": {"ok": False}})
    r = asyncio.run(sched.create_meeting_event("t", "l", "d", ctx))
    assert "error" in r


# ── 예외 경로 (PRD 11절) ───────────────────────────────────────
def test_safety_requests_are_caught():
    for t in ["참가자 연락처 알려 줘", "집 주소 어디예요", "모임 끝나고 태워 줄 수 있어요?", "카톡 아이디 주세요"]:
        assert guards.is_safety_request(t), t


def test_normal_requests_are_not_caught():
    for t in ["제주시에서 평일 저녁에 배드민턴 칠 사람", "진행", "1", "이번 AI 캠프 끝나도 바이브 코딩 공부"]:
        assert not guards.is_safety_request(t), t


def test_off_topic_skips_search_and_guides():
    ctx = Ctx({"profile": {"interests": []}})
    assert guards.skip_if_off_topic(ctx) is not None
    assert "관심사" in guards.guide_if_off_topic(ctx).parts[0].text
    assert ctx.state["off_topic"] is True
    assert guards.skip_if_off_topic(Ctx({"profile": {"interests": ["풋살"], "region": "제주시", "availability": ["평일 저녁"]}})) is None


# ── F-01 빠진 값은 한 번만 되묻는다 ──────────────────────────
def test_missing_region_and_time_are_asked_once():
    ctx = Ctx({"profile": {"interests": ["바이브 코딩"], "region": None, "availability": [], "missing": []}})
    assert guards.skip_if_off_topic(ctx) is not None          # 검색하지 않고
    text = guards.guide_if_off_topic(ctx).parts[0].text       # 묻는다
    assert "지역" in text and "언제" in text and ctx.state["asking"] is True
    # 답했는데도 여전히 빠졌으면 다시 묻지 않고 기본값으로 진행한다
    assert guards.skip_if_off_topic(ctx) is None
    assert guards.guide_if_off_topic(ctx) is None
    assert ctx.state["asked_missing"] is False                 # 다음 새 요청에서는 다시 물을 수 있음


def test_complete_profile_is_not_asked():
    ctx = Ctx({"profile": {"interests": ["풋살"], "region": "제주시", "availability": ["평일 저녁"]}})
    assert guards.skip_if_off_topic(ctx) is None and guards.guide_if_off_topic(ctx) is None


# ── 일정 코드화: 빈 시간 응답 읽기 ─────────────────────────────
def test_free_windows_converts_utc_to_korea_time():
    w = schedule_code.free_windows({"slots": [{"startTime": "2026-12-09T09:00:00Z", "endTime": "2026-12-09T13:00:00Z"}]})
    assert w == ["2026-12-09T18:00:00|2026-12-09T22:00:00"]


def test_primary_calendar_is_chosen():
    cals = {"items": [{"id": "ko.south_korea#holiday@group.v.calendar.google.com"}, {"id": "me@x.kr", "primary": True}]}
    assert schedule_code._primary_id(cals) == "me@x.kr"


# ── F-06: Gemini Enterprise 사용자 토큰을 먼저 쓴다 ─────────────
def test_gemini_enterprise_user_token_is_used_first(monkeypatch):
    ca = load("hondi.calendar_auth", "hondi/calendar_auth.py")
    monkeypatch.setenv("HONDI_GE_AUTH_ID", "hondi-calendar")
    assert ca.calendar_headers({"hondi-calendar": "abc"}) == {"Authorization": "Bearer abc"}
    assert ca.calendar_headers({"temp:hondi-calendar": "xyz"}) == {"Authorization": "Bearer xyz"}
    assert ca.calendar_headers({"hondi-calendar_0": "edu"}) == {"Authorization": "Bearer edu"}  # 교안 Day6 키 형식
    monkeypatch.delenv("HONDI_GE_AUTH_ID")
    assert ca.user_token({"hondi-calendar": "abc"}) == ""   # 설정이 없으면 웹 앱처럼 토큰 파일을 쓴다


# ── F-06: Gemini Enterprise 화면에는 내부 단계 글 대신 요약을 보여 준다 ──
def test_gemini_enterprise_view_hides_internal_and_summarizes(monkeypatch):
    gv = load("hondi.ge_view", "hondi/ge_view.py")
    monkeypatch.delenv("HONDI_GE_AUTH_ID", raising=False)
    assert gv.enabled() is False                      # 웹 앱·로컬은 그대로
    monkeypatch.setenv("HONDI_GE_AUTH_ID", "hondi-calendar")
    assert gv.enabled() is True

    class Ev:
        def __init__(self, author):
            self.author, self.content = author, "내용"
    for a in ("profile", "organize", "explore_events"):
        e = Ev(a)
        gv.hide_internal(e)
        assert e.content is None
    for a in ("matching", "search_suggestions", "hondi", "meeting"):
        e = Ev(a)
        gv.hide_internal(e)
        assert e.content == "내용"

    state = {
        "profile": {"interests": ["AI 에이전트"], "region": "제주시", "availability": ["평일 저녁"], "recurring": "매주"},
        "opportunities": {"judgement": "정기 스터디는 없어요.", "items": [
            {"kind": "행사", "title": "AI 컨퍼런스", "date": "2026-12-08", "place": "제주시", "source_id": "e1"}]},
        "sources_events": [{"id": "e1", "title": "jeju.kr", "url": "https://x.example/1"}],
        "group": {"members": [{"display_name": "관우", "region": "제주시 동지역", "mode": "오프라인"}],
                  "count_including_user": 2, "decisions": [{"observed": "a"}, {"observed": "b"}]},
    }
    txt = gv.opportunities_text(state)
    assert "AI 에이전트" in txt and "정기 스터디는 없어요." in txt and "[jeju.kr](https://x.example/1)" in txt
    assert "{" not in txt                              # JSON이 그대로 보이지 않는다
    g = gv.group_text(state)
    assert "관우" in g and "사용자 포함 2명" in g and "1. a" in g and "2. b" in g
    assert gv.opportunities_text({}) == "" and gv.group_text({}) == ""

    dup = {"opportunities": {"judgement": "j", "items": [
        {"kind": "모임", "title": "위니빌리지"}, {"kind": "행사", "title": "위니빌리지 (스터디)"}, {"kind": "모임", "title": "제주AX단"}]}}
    assert gv.opportunities_text(dup).count("위니빌리지") == 1   # 같은 곳은 한 번만

    class P:
        def __init__(self, t):
            self.text, self.thought = t, False
    class C:
        def __init__(self, t):
            self.parts = [P(t)]
    class E:
        def __init__(self, t):
            self.content = C(t)
    e = E("일정 맞추기")
    gv.space(e)
    assert e.content.parts[0].text == "\n\n일정 맞추기"       # 이어 붙지 않게 문단 나누기
    gv.space(e)
    assert e.content.parts[0].text == "\n\n일정 맞추기"


# ── 공개 웹 앱(코드 없이 캘린더 열기): 캘린더에 쓰는 글은 정해진 형식·길이로만 ──
def test_calendar_text_is_sanitized():
    assert sched.safe_summary("[혼디] AI 에이전트·바이브 코딩 첫 모임") == "[혼디] AI 에이전트·바이브 코딩 첫 모임"
    s = sched.safe_summary("광고 https://spam.example 지금 클릭\n" + "가" * 200)
    assert s.startswith("[혼디] ") and s.endswith(" 첫 모임") and "http" not in s and "\n" not in s and len(s) <= 45
    assert sched.safe_summary("") == "[혼디] 관심사 첫 모임"
    d = sched.safe_text("진행안 www.x.com 끝\x07", 600)
    assert "www" not in d and "\x07" not in d
    assert len(sched.safe_text("가" * 1000, 600)) == 600


# ── 지역 고르기: 참가자가 있는 지역(제주·서울·부산·인천)만 매칭, 나머지는 관심 등록 ──
def test_region_matching_by_city():
    assert participants.city_of("") == "제주" and participants.city_of("애월읍") == "제주"
    assert participants.city_of("서울 마포구") == "서울" and participants.city_of("인천 부평구") == "인천" and participants.city_of("송도") == "인천"
    assert participants.city_of("전주시") == "" and not participants.is_pilot("전주시")
    r = participants.find_group(["배드민턴"], [], ["평일 저녁"], "전주시")
    assert r["enough"] is False and r["members"] == [] and r["decisions"][0]["reason"] == "시범 지역 밖"
    j = participants.find_group(["AI 에이전트", "바이브 코딩"], ["개발 스터디"], ["평일 저녁"], "제주시")
    assert j["enough"] is True and j["level"] == 2 and j["count_including_user"] == 4   # 제주 데모 흐름은 그대로
    b = participants.find_group(["배드민턴"], [], ["평일 저녁"], "부산")
    assert b["enough"] and {m["display_name"] for m in b["members"]} == {"여포", "초선"}   # 부산 사람만
    w = participants.find_group(["산책", "둘레길"], [], ["주말 오전"], "인천")
    assert w["enough"] and all(m["mode"] == "오프라인" for m in w["members"])            # 걷기는 온라인 없음


def test_find_group_region_comes_from_profile():
    class T:
        name = "find_group"
    class Ctx:
        state = {"profile": {"region": "부산"}}
    args = {"region": "제주시"}
    sched.fill_region(T(), args, Ctx())
    assert args["region"] == "부산"
    Ctx.state = {"profile": {}}
    sched.fill_region(T(), args, Ctx())
    assert args["region"] == "제주시"


# ── 모임 장소: 모인 사람들의 가운데 동네와, 거기서 가장 가까운 찾은 장소 ──
def test_meet_area_and_nearest_place():
    geo = load("hondi.geo", "hondi/geo.py")
    members = [{"display_name": "관우", "region": "제주시 아라동", "mode": "오프라인"},
               {"display_name": "제갈량", "region": "제주시 노형동", "mode": "오프라인"},
               {"display_name": "유비", "region": "제주시 조천읍", "mode": "온라인"}]       # 온라인은 빼고 계산
    a = geo.meet_area("제주시", members)
    assert a["name"].startswith("제주시 ") and "유비" not in a["from"] and a["from"] == ["나", "관우", "제갈량"]
    assert 33.45 < a["lat"] < 33.52 and 126.45 < a["lng"] < 126.56
    places = [{"title": "청년다락 1호점", "place": "제주시 삼도동"}, {"title": "OO 카페", "place": "제주시 구좌읍"},
              {"title": "이름만 있는 곳", "place": ""}]
    assert geo.pick_nearest_place(a, places)["title"] == "청년다락 1호점"
    b = geo.meet_area("부산", [{"display_name": "여포", "region": "부산 부산진구 서면", "mode": "오프라인"}])
    assert b["name"].startswith("부산 ")
    assert geo.meet_area("", []) ["name"].startswith("제주시")


# ── 최대 인원: 처음 만나는 자리는 작게, 넘치면 잘 맞는 사람부터 ──
def test_group_has_max_size():
    assert participants.max_group(["배드민턴"]) == 4 and participants.max_group(["풋살"]) == 10
    assert participants.max_group(["러닝"]) == 8 and participants.max_group(["AI 에이전트"]) == 6
    many = [{"id": f"p{i}", "matched_interests": ["a"] * (i % 3), "mode": "온라인" if i % 2 else "오프라인"} for i in range(9)]
    picked, extra = participants._cap(many, 6)
    assert len(picked) == 5 and extra == 4                     # 나 포함 6명
    assert len(picked[0]["matched_interests"]) == 2            # 관심사가 많이 겹치는 사람부터


# ── 열린 모임: 모임장은 한 명, 나중에 같은 조건으로 오면 참여 신청만 ──
def test_open_meeting_join_instead_of_new_host():
    mt = load("hondi.meetings", "hondi/meetings.py")
    mt.OPEN_MEETINGS.clear()
    host = {"profile": {"interests": ["배드민턴"], "region": "부산", "availability": ["평일 저녁"]},
            "schedule": {"start": "2026-12-09T19:00:00", "end": "2026-12-09T20:30:00", "weekday": "수"},
            "group": {"max_size": 4, "count_including_user": 3}}
    m = mt.register(host, {"summary": "[혼디] 배드민턴 첫 모임", "location": "부산 OO 체육관"})
    # 같은 관심사·도시·시간대 → 찾음 (남은 자리 1)
    f = mt.find_open({"interests": ["배드민턴"], "region": "부산 해운대구", "availability": ["평일 저녁"]})
    assert f["id"] == m["id"] and f["seats_left"] == 1
    # 다른 도시·다른 시간대·다른 관심사 → 없음
    assert mt.find_open({"interests": ["배드민턴"], "region": "서울", "availability": ["평일 저녁"]}) == {}
    assert mt.find_open({"interests": ["배드민턴"], "region": "부산", "availability": ["주말 오전"]}) == {}
    assert mt.find_open({"interests": ["독서 모임"], "region": "부산", "availability": ["평일 저녁"]}) == {}
    # 참여 신청: 자리 하나 → 성공, 다음은 가득 참
    assert mt.join(m["id"], "", "u1")["ok"] is True
    full = mt.join(m["id"])
    assert full["ok"] is False and full["reason"] == "full"
    assert not mt.leave(m["id"])                                    # 신청하지 않은 기기(번호 없음)는 못 줄임
    assert mt.leave(m["id"], "u1") and mt.join(m["id"], "", "u9")["ok"] is True   # 취소하면 자리가 다시 남
    assert mt.join("없는번호")["reason"] == "gone"


# ── 진행자: 모두 한 번씩 돌아가며 (혼디가 랜덤 배정) ──
def test_rotation_everyone_once_before_repeat():
    rot = sched.rotation_for([{"display_name": "관우"}, {"display_name": "장비"}, {"display_name": "유비"}])
    assert len(rot) == 4 and set(rot) == {"나", "관우", "장비", "유비"}
    two = sched.rotation_for([{"display_name": "관우"}])
    assert len(two) == 4 and two[0] == two[2] and two[1] == two[3] and set(two) == {"나", "관우"}


# ── 실제 대기자도 매칭에 들어간다 (자기 자신은 빼고, 열린 모임에 들어가면 초대됨으로) ──
def test_real_waiters_join_matching(monkeypatch, tmp_path):
    mt = load("hondi.meetings", "hondi/meetings.py")
    monkeypatch.setattr(mt, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mt, "WAIT_FILE", tmp_path / "waitlist.json")
    monkeypatch.setattr(participants, "WAIT_FILE", tmp_path / "waitlist.json")
    # 전주처럼 가상 참가자가 없는 도시는 빼고, 인천에서 AI 공부: 가상 참가자 없음 → 실제 대기자만으로 모이는지
    a = mt.add_wait({"interests": ["AI 에이전트"], "region": "인천 부평구", "availability": ["평일 저녁"]}, "short", "sid-A")
    b = mt.add_wait({"interests": ["AI 에이전트"], "region": "인천 부평구", "availability": ["평일 저녁"]}, "short", "sid-B")
    g = participants.find_group(["AI 에이전트"], [], ["평일 저녁"], "인천 부평구", "sid-C")
    assert g["enough"] is True and {m.get("wait_id") for m in g["members"]} == {a["id"], b["id"]}
    mine = participants.find_group(["AI 에이전트"], [], ["평일 저녁"], "인천 부평구", "sid-A")
    assert all(m.get("wait_id") != a["id"] for m in mine["members"])        # 자기 자신과는 매칭 안 함
    # 모임이 열리면 그 대기자들은 '초대됨'이 되어 다음 매칭에서 빠진다
    mt.register({"profile": {"interests": ["AI 에이전트"], "region": "인천 부평구"}, "schedule": {"start": "2026-12-09T19:00:00", "weekday": "수"},
                 "group": g}, {"summary": "[혼디] AI 첫 모임", "location": "인천 카페"})
    assert mt.list_waits()[a["id"]]["status"] == "invited"
    again = participants.find_group(["AI 에이전트"], [], ["평일 저녁"], "인천 부평구", "sid-D")
    assert all(not m.get("wait_id") for m in again["members"])
    assert mt.cancel_wait(b["id"]) and b["id"] not in mt.list_waits()


# ── 원하는 인원: 여는 사람이 최소~최대 안에서 고르고, 남은 자리는 열린 모임으로 계속 모집 ──
def test_target_size_and_recruiting():
    mt = load("hondi.meetings", "hondi/meetings.py")
    g = {"min_size": 3, "max_size": 6, "count_including_user": 3}
    assert mt.clamp_target("진행 5명", g) == 5
    assert mt.clamp_target("진행 9명", g) == 6        # 활동별 최대를 넘지 않음
    assert mt.clamp_target("진행 1명", g) == 3        # 지금 인원·최소 인원 아래로 내려가지 않음
    assert mt.clamp_target("진행", g) == 3
    mt.OPEN_MEETINGS.clear()
    m = mt.register({"profile": {"interests": ["독서 모임"], "region": "서울"}, "target_size": 5,
                     "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"}, "group": {**g, "members": []}},
                    {"summary": "[혼디] 독서 첫 모임", "location": "서울 북카페"})
    f = mt.find_open({"interests": ["독서 모임"], "region": "서울", "availability": ["주말 오후"]})
    assert f["id"] == m["id"] and f["seats_left"] == 2   # 5명 중 3명 → 2자리 더 모집


# ── 허점 보완: 내 모임은 나에게 다시 안 뜨고, 거절한 모임도 빼고, 같은 대기는 한 번만 ──
def test_open_meeting_excludes_own_and_declined(monkeypatch, tmp_path):
    mt = load("hondi.meetings", "hondi/meetings.py")
    monkeypatch.setattr(mt, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mt, "WAIT_FILE", tmp_path / "waitlist.json")
    mt.OPEN_MEETINGS.clear()
    prof = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    m = mt.register({"profile": prof, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"max_size": 8, "count_including_user": 3, "members": []}}, {"summary": "[혼디] 러닝 첫 모임"}, "host-sid")
    assert mt.find_open(prof, "host-sid") == {}                       # 내가 연 모임은 안 뜸
    assert mt.find_open(prof, "other-sid")["id"] == m["id"]
    assert mt.find_open(prof, "other-sid", [m["id"]]) == {}           # 거절한 모임은 다시 안 뜸
    a = mt.add_wait(prof, "short", "s1")
    b = mt.add_wait(prof, "chose", "s1")
    assert a["id"] == b["id"] and len(mt.list_waits()) == 1 and mt.list_waits()[a["id"]]["reason"] == "chose"
    assert mt.add_wait(prof, "short", "s2")["id"] != a["id"]          # 다른 사람(대화)은 따로


# ── 남은 자리: 먼저 기다린 대기자에게 자동 초대 (조건이 맞는 사람만, 자리 수만큼) ──
def test_open_meeting_invites_waiters_for_empty_seats(monkeypatch, tmp_path):
    mt = load("hondi.meetings", "hondi/meetings.py")
    monkeypatch.setattr(mt, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mt, "WAIT_FILE", tmp_path / "waitlist.json")
    mt.OPEN_MEETINGS.clear()
    w1 = mt.add_wait({"interests": ["독서 모임"], "region": "서울 마포구", "availability": ["주말 오후"]}, "short", "a")
    w2 = mt.add_wait({"interests": ["독서 모임"], "region": "서울", "availability": ["주말 오후"]}, "short", "b")
    w3 = mt.add_wait({"interests": ["독서 모임"], "region": "부산", "availability": ["주말 오후"]}, "short", "c")   # 도시 다름
    m = mt.register({"profile": {"interests": ["독서 모임"], "region": "서울"}, "target_size": 4,
                     "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"}, "group": {"count_including_user": 3, "members": []}},
                    {"summary": "[혼디] 독서 첫 모임"}, "host")
    waits = mt.list_waits()
    assert waits[w1["id"]]["status"] == "invited"             # 먼저 기다린 사람 1명만 (남은 자리 1)
    assert waits[w2["id"]]["status"] == "waiting" and waits[w3["id"]]["status"] == "waiting"
    assert mt.public(mt.OPEN_MEETINGS[m["id"]])["seats_left"] == 0 and "host_owner" not in mt.public(m) and "pending" not in mt.public(m)


# ── 초대는 '보류': 수락해야 확정, 거절하면 다음 대기자에게. 마감·지난 모임은 안 뜸. 늦게 온 사람도 진행 순서에 ──
def _mt(monkeypatch, tmp_path):
    mt = load("hondi.meetings", "hondi/meetings.py")
    monkeypatch.setattr(mt, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mt, "WAIT_FILE", tmp_path / "waitlist.json")
    monkeypatch.setattr(mt, "REPORT_FILE", tmp_path / "reports.json")
    mt.OPEN_MEETINGS.clear()
    return mt


def test_invite_hold_accept_decline_passes_seat(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["독서 모임"], "region": "서울", "availability": ["주말 오후"]}
    w1, w2 = mt.add_wait(p, "short", "a"), mt.add_wait(p, "short", "b")
    mine = mt.add_wait(p, "short", "host")                     # 연 사람 자신의 대기는 초대하지 않음
    m = mt.register({"profile": p, "target_size": 4, "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"},
                     "group": {"count_including_user": 3, "members": []}, "rotation": ["나", "A", "B", "나"]},
                    {"summary": "[혼디] 독서"}, "host")
    assert m["pending"] == [w1["id"]] and m["count"] == 3 and mt.seats_left(m) == 0
    assert mt.list_waits()[mine["id"]]["status"] == "closed"   # 모임을 열면 같은 조건의 내 대기는 '정리됨'(매칭 제외)
    assert mt.decline(w1["id"])["ok"]                          # 거절 → 다음 대기자에게
    assert m["pending"] == [w2["id"]] and mt.list_waits()[w1["id"]]["status"] == "waiting"
    assert mt.accept(w2["id"], "B2")["ok"] and m["count"] == 4 and m["pending"] == []
    assert "B2" in m["rotation"]                               # 늦게 온 사람도 진행 순서에
    assert mt.cancel_wait(w2["id"]) and m["count"] == 3         # 확정 뒤 취소하면 자리 반환


def test_closed_or_past_meeting_is_hidden(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    m = mt.register({"profile": p, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"max_size": 8, "count_including_user": 3, "members": []}}, {"summary": "러닝"}, "h")
    assert mt.find_open(p, "x")["id"] == m["id"]
    assert not mt.close(m["id"], "someone-else") and mt.close(m["id"], "h")
    assert mt.find_open(p, "x") == {} and not mt.join(m["id"])["ok"]
    m2 = mt.register({"profile": p, "schedule": {"start": "2020-01-02T19:30:00", "weekday": "목"},
                      "group": {"max_size": 8, "count_including_user": 3, "members": []}}, {"summary": "옛 러닝"}, "h")
    assert m2["last_date"] == "2020-01-23" and not mt.is_open(m2) and mt.find_open(p, "x") == {}


def test_join_link_owner_rules(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    m = mt.register({"profile": p, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"max_size": 8, "count_including_user": 3, "members": []}}, {"summary": "러닝"}, "h")
    assert mt.join(m["id"], "", "h")["reason"] == "own"         # 내가 연 모임엔 신청 불가
    r = mt.join(m["id"], "", "g")
    assert r["pending"] and m["count"] == 3 and mt.seats_left(m) == 4   # 신청은 자리만 잡고, 모임장 수락 전엔 확정 아님
    assert mt.join(m["id"], "", "g").get("already")             # 같은 기기 두 번은 한 번
    assert not mt.decide(m["id"], r["app_id"], "g", True)["ok"]  # 신청자가 스스로 수락 못 함
    assert mt.decide(m["id"], r["app_id"], "h", True)["ok"] and m["count"] == 4 and mt.app_status(m, "g") == "accepted"
    assert not mt.leave(m["id"], "stranger") and mt.leave(m["id"], "g") and m["count"] == 3
    r2 = mt.join(m["id"], "", "k")
    assert mt.decide(m["id"], r2["app_id"], "h", False)["ok"] and mt.app_status(m, "k") == "rejected" and m["count"] == 3
    r3 = mt.join(m["id"], "", "z"); assert mt.leave(m["id"], "z") and mt.app_status(m, "z") == "cancelled"
    assert mt.public(m)["pending_apps"] == 0 and "applications" not in mt.public(m)

def test_invite_expiry_rotation_cleanup_and_min(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["독서 모임"], "region": "서울", "availability": ["주말 오후"]}
    w1, w2 = mt.add_wait(p, "short", "a"), mt.add_wait(p, "short", "b")
    d = mt._load(); d["w7"] = {"id": "w7", "status": "waiting", "owner": "z", "created": "2026-12-01 10:00", **p}; mt._save(d)
    m = mt.register({"profile": p, "target_size": 5, "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"},
                     "group": {"count_including_user": 3, "min_size": 3, "members": [
                         {"display_name": "민지"}, {"display_name": "먼저 기다린 이용자 7", "wait_id": "w7"}]},
                     "rotation": ["나", "민지", "먼저 기다린 이용자 7", "나"]}, {"summary": "독서"}, "host")
    assert sorted(m["pending"]) == sorted([w1["id"], w2["id"]])
    # 24시간 지난 초대 → 자동 거절, 대기로 (다른 대기자가 없으니 자리는 빈 채로)
    d = mt._load(); d[w1["id"]]["invited_at"] = "2000-01-01 00:00"; mt._save(d)
    mt.sweep()
    assert m["pending"] == [w2["id"]] and mt._load()[w1["id"]]["note"] == "invite_expired"
    # 수락하면 '나'의 두 번째 자리를 넘겨받음 (모두 한 번씩)
    assert mt.accept(w2["id"], "하늘")["ok"] and sorted(m["rotation"]) == sorted(["나", "민지", "먼저 기다린 이용자 7", "하늘"])
    # 처음 함께 매칭된 대기자가 나가면: 진행 순서에서 빠지고 남은 사람이 맡음
    m["pending"] = []; mt._set_status(["w7"], "joined", m)
    mt._release({"id": "w7", "meeting": {"id": m["id"]}})
    assert "먼저 기다린 이용자 7" not in m["rotation"] and m["count"] == 3
    # 최소 인원 밑으로 → 경고 + 마감했던 모집 다시 열기
    mt.close(m["id"], "host"); assert not mt.is_open(m)
    mt._release({"id": w2["id"], "meeting": {"id": m["id"]}})
    assert m["below_min"] and m["reopened"] and mt.is_open(m) and "하늘" not in m["rotation"]


def test_orphan_invite_returns_to_waiting(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    w = mt.add_wait(p, "short", "a")
    m = mt.register({"profile": p, "target_size": 5, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 3, "members": []}}, {"summary": "러닝"}, "h")
    assert mt._load()[w["id"]]["status"] == "invited"
    mt.OPEN_MEETINGS.clear()                                   # 서버 재시작
    assert mt.list_waits()[w["id"]]["status"] == "waiting"


def test_close_cancels_pending_and_keeps_other_timeslot_wait(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    w = mt.add_wait(p, "short", "a")
    weekend = mt.add_wait({**p, "availability": ["주말 오전"]}, "short", "a")
    m = mt.register({"profile": p, "target_size": 5, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 3, "members": []}}, {"summary": "러닝"}, "h")
    assert m["pending"] == [w["id"]]
    assert mt.accept(w["id"], "A")["ok"] and weekend["id"] in mt.list_waits()   # 주말 대기는 남음
    w2 = mt.add_wait(p, "short", "b")
    assert m["pending"] == [] and mt.list_waits()[w2["id"]]["status"] == "waiting"
    mt.invite_waiters(m); assert m["pending"] == [w2["id"]]
    mt.close(m["id"], "h")
    assert m["pending"] == [] and mt.list_waits()[w2["id"]]["note"] == "invite_cancelled"


def test_member_who_left_before_register_is_not_counted(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    a = mt.add_wait(p, "short", "a")
    b = mt.add_wait(p, "short", "b")
    assert a["no"] != b["no"]
    mt.cancel_wait(a["id"])
    assert mt.add_wait(p, "short", "c")["no"] not in (a["no"], b["no"])   # 지워져도 번호를 다시 쓰지 않음
    members = [{"display_name": "민지"}, {"display_name": "A", "wait_id": a["id"]}, {"display_name": "B", "wait_id": b["id"]}]
    m = mt.register({"profile": p, "target_size": 4, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 4, "min_size": 3, "members": members}, "rotation": ["나", "A", "민지", "B"]},
                    {"summary": "러닝"}, "h")
    assert m["count"] == 3 and "A" not in m["rotation"] and m["members_wait"] == [b["id"]]   # 취소한 A는 빠짐


def test_finished_meeting_is_purged(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    m = mt.register({"profile": p, "schedule": {"start": "2020-01-02T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 3, "members": []}}, {"summary": "옛 러닝"}, "h")
    mt.sweep()
    assert m["id"] not in mt.OPEN_MEETINGS


def test_wait_expires_after_7_days_and_declined_owner_not_invited(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    old = mt.add_wait(p, "short", "old")
    d = mt._load(); d[old["id"]]["created"] = "2000-01-01 00:00"; mt._save(d)
    no = mt.add_wait(p, "short", "no")
    m = mt.register({"profile": p, "target_size": 5, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 4, "members": []}}, {"summary": "러닝"}, "h")
    # register 안의 정리 전에 초대될 수 있으니, 정리를 먼저 돌린 상태를 본다
    mt.sweep()
    assert mt.list_waits()[old["id"]]["status"] == "closed" and mt.list_waits()[old["id"]]["note"] == "wait_expired"
    mt.decline(no["id"])                     # 거절 → 다시 대기
    mt.decline_open(m["id"], "no")           # '신청 안 할래요'
    m["declined"] = []                        # 대기 번호 기준 거절 기록이 없어도
    mt.invite_waiters(m)
    assert mt.list_waits()[no["id"]]["status"] == "waiting"   # 기기 기준으로 다시 초대하지 않음


def test_public_rotation_says_host_not_me(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    m = mt.register({"profile": p, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"}, "rotation": ["나", "민지", "나", "민지"],
                     "group": {"count_including_user": 2, "members": [{"display_name": "민지"}]}}, {"summary": "러닝"}, "h")
    assert mt.public(m)["rotation"] == ["모임장", "민지", "모임장", "민지"] and m["rotation"][0] == "나"


def test_gemini_enterprise_join_is_confirmed_at_once(monkeypatch, tmp_path):
    # Gemini Enterprise에는 모임장 수락 화면이 없다 → 신청 즉시 확정. 웹은 그대로 모임장 수락
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["보드게임"], "region": "제주시", "availability": ["주말 오후"]}
    m = mt.register({"profile": p, "target_size": 5, "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"},
                     "group": {"count_including_user": 3, "members": []}, "rotation": ["나", "A", "B", "나"]},
                    {"summary": "[혼디] 보드게임"}, "host")
    monkeypatch.delenv("HONDI_GE_AUTH_ID", raising=False)
    web = mt.join(m["id"], "", "web-user")
    assert web["status"] == "pending" and m["count"] == 3
    monkeypatch.setenv("HONDI_GE_AUTH_ID", "hondi-calendar")
    ge = mt.join(m["id"], "", "ge-user")
    assert ge["status"] == "accepted" and m["count"] == 4 and "ge-user" in m["joined_owners"]
    assert mt.join(m["id"], "", "ge-user")["already"]          # 두 번 신청해도 한 번


# ── 안전: 모임에 들어온 뒤 신고·내보내기 (코드가 판단) ──
def _safety_meeting(mt, monkeypatch, size=6):
    monkeypatch.delenv("HONDI_GE_AUTH_ID", raising=False)
    p = {"interests": ["보드게임"], "region": "제주시", "availability": ["주말 오후"]}
    m = mt.register({"profile": p, "target_size": size, "schedule": {"start": "2026-12-12T15:00:00", "weekday": "토"},
                     "group": {"count_including_user": 1, "members": []}, "rotation": ["나", "나", "나", "나"]},
                    {"summary": "[혼디] 보드게임"}, "host")
    for u in ("u1", "u2", "u3"):
        a = mt.join(m["id"], "", u)
        assert mt.decide(m["id"], a["app_id"], "host", True)["ok"]
    return m, p


def test_kick_removes_member_and_blocks_rejoin(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    m, p = _safety_meeting(mt, monkeypatch)
    assert m["count"] == 4
    seen = mt.members_for(m, "host")
    assert len(seen) == 3 and all("owner" not in x for x in seen)      # 화면에는 기기 번호를 보내지 않음
    assert mt.members_for(m, "stranger") == []                         # 모임 밖 사람은 목록을 못 봄
    key = next(x["key"] for x in seen if x["name"] == mt.OPEN_MEETINGS[m["id"]]["join_names"]["u1"])
    assert mt.kick(m["id"], "u2", key)["reason"] == "forbidden"         # 모임장만 내보낼 수 있음
    assert mt.kick(m["id"], "host", key)["ok"]
    assert m["count"] == 3 and "u1" not in m["joined_owners"] and mt.app_status(m, "u1") == "removed"
    assert mt.join(m["id"], "", "u1")["reason"] == "removed"            # 같은 모임에 다시 신청 못 함
    assert mt.find_open(p, "u1") == {}                                  # 열린 모임 안내에도 안 나옴
    assert mt.find_open(p, "u9")["id"] == m["id"]                       # 다른 사람에게는 그대로 보임
    assert "kicked_owners" not in mt.public(m)


def test_two_reports_from_different_people_block(monkeypatch, tmp_path):
    mt = _mt(monkeypatch, tmp_path)
    m, p = _safety_meeting(mt, monkeypatch)
    key = {x["name"]: x["key"] for x in mt.members_for(m, "host")}[m["join_names"]["u3"]]
    assert mt.report(m["id"], "stranger", key, "sales")["reason"] == "forbidden"   # 같은 모임 사람만 신고
    k1 = next(x["key"] for x in mt.members_for(m, "u1") if x["name"] == m["join_names"]["u3"])
    assert mt.report(m["id"], "u1", k1, "sales")["ok"]
    assert mt.report(m["id"], "u1", k1, "contact")["ok"] and mt.report_count("u3") == 1   # 같은 사람이 여러 번 → 한 번
    assert not mt.blocked("u3")
    assert mt.report(m["id"], "host", key, "recruit")["ok"]
    assert mt.blocked("u3")                                             # 서로 다른 두 사람 → 제한
    other = mt.register({"profile": p, "target_size": 6, "schedule": {"start": "2026-12-13T15:00:00", "weekday": "일"},
                         "group": {"count_including_user": 1, "members": []}, "rotation": ["나"] * 4}, {"summary": "[혼디] 보드게임 2"}, "h2")
    assert mt.join(other["id"], "", "u3")["reason"] == "blocked"        # 다른 모임에도 신청 못 함
    assert mt.find_open(p, "u3") == {}
    w = mt.add_wait(p, "short", "u3")
    assert w["status"] == "closed" and w["note"] == "blocked"           # 대기는 기록만, 매칭·초대에는 안 들어감
    assert mt.invite_waiters(other) == []


def test_kick_invited_waiter_goes_back_to_waiting(monkeypatch, tmp_path):
    # 대기하다 초대를 수락한 사람도 내보낼 수 있다: 인원에서 빠지고 다시 대기, 이 모임에는 다시 초대하지 않음
    mt = _mt(monkeypatch, tmp_path)
    p = {"interests": ["러닝"], "region": "부산", "availability": ["평일 저녁"]}
    w = mt.add_wait(p, "short", "waiter")
    m = mt.register({"profile": p, "target_size": 4, "schedule": {"start": "2026-12-10T19:30:00", "weekday": "목"},
                     "group": {"count_including_user": 1, "members": []}, "rotation": ["나"] * 4}, {"summary": "러닝"}, "host")
    assert mt.accept(w["id"])["ok"] and m["count"] == 2
    key = next(x["key"] for x in mt.members_for(m, "host"))
    assert any(x["host"] for x in mt.members_for(m, "waiter"))          # 대기자도 모임장을 신고할 수 있게 보임
    assert mt.kick(m["id"], "host", key, "offtopic")["ok"]
    assert m["count"] == 1 and mt.list_waits()[w["id"]]["status"] == "waiting" and mt.report_count("waiter") == 1
    assert mt.invite_waiters(m) == [] and mt.find_open(p, "waiter") == {}
