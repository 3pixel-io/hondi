# 모임 장소 추천용 위치 계산 (코드가 정함, 모델이 지어내지 않게)
#  - 사용자와 '직접 오는' 참가자들의 동네 위치로 가운데 지점을 구하고, 가장 가까운 동네 이름을 붙인다.
#  - 좌표는 동네(행정동·읍면) 중심의 대략적인 값이다. 실제 주소는 쓰지 않는다.
#  - 검색으로 찾은 장소에 동네 이름이 들어 있으면, 가운데 지점에서 가장 가까운 곳을 고른다 (좌표는 검색 결과에 없으므로).
import math

# 동네 중심 (대략). 가상 참가자가 사는 곳 + 시내 주요 동네
PLACES = {
    # 제주
    "제주시 아라동": (33.470, 126.545), "제주시 오라동": (33.490, 126.520), "제주시 노형동": (33.483, 126.480),
    "제주시 연동": (33.488, 126.497), "제주시 일도동": (33.512, 126.530), "제주시 이도동": (33.505, 126.535),
    "제주시 삼도동": (33.510, 126.520), "제주시 용담동": (33.510, 126.505), "제주시 화북동": (33.520, 126.570),
    "제주시 외도동": (33.490, 126.430), "제주시 애월읍": (33.463, 126.330), "제주시 조천읍": (33.538, 126.635),
    "제주시 구좌읍": (33.520, 126.850), "제주시 한림읍": (33.410, 126.270), "서귀포시 대정읍": (33.225, 126.250),
    "서귀포시": (33.254, 126.560),
    # 서울
    "서울 마포구": (37.566, 126.901), "서울 성동구": (37.563, 127.037), "서울 종로구": (37.573, 126.979),
    "서울 노원구": (37.654, 127.056), "서울 은평구": (37.602, 126.929), "서울 중구": (37.564, 126.997),
    "서울 용산구": (37.532, 126.990), "서울 강남구": (37.517, 127.047),
    # 부산
    "부산 부산진구": (35.158, 129.060), "부산 수영구": (35.145, 129.113), "부산 사하구": (35.104, 128.975),
    "부산 해운대구": (35.163, 129.164), "부산 기장군": (35.244, 129.222), "부산 동래구": (35.205, 129.084),
    "부산 연제구": (35.176, 129.080),
    # 인천
    "인천 연수구 송도동": (37.382, 126.656), "인천 연수구": (37.410, 126.678), "인천 부평구": (37.507, 126.722),
    "인천 남동구": (37.447, 126.731), "인천 미추홀구": (37.464, 126.650), "인천 서구 청라": (37.535, 126.645),
    "인천 중구 영종동": (37.492, 126.493), "인천 강화군": (37.747, 126.488),
}
CITY_CENTER = {"제주": (33.4996, 126.5312), "서울": (37.5665, 126.9780), "부산": (35.1796, 129.0756), "인천": (37.4563, 126.7052)}
ALIASES = {"서면": "부산 부산진구", "해운대": "부산 해운대구", "애월": "제주시 애월읍", "조천": "제주시 조천읍", "구좌": "제주시 구좌읍",
           "송도": "인천 연수구 송도동", "청라": "인천 서구 청라", "부평": "인천 부평구", "영종": "인천 중구 영종동", "홍대": "서울 마포구", "성수": "서울 성동구"}


def _short(name: str) -> str:
    """'제주시 오라동' → '오라동' (장소 이름과 맞춰 볼 때 쓰는 낱말)"""
    return name.split()[-1]


def locate(text: str):
    """글 속의 동네 이름으로 좌표를 찾는다. 가장 구체적인(긴) 이름을 먼저 본다. 못 찾으면 None."""
    t = (text or "").replace(" ", "")
    for name in sorted(PLACES, key=len, reverse=True):
        if name.replace(" ", "") in t or _short(name) in t:
            return PLACES[name]
    for alias, name in ALIASES.items():
        if alias in t:
            return PLACES[name]
    for city, xy in CITY_CENTER.items():
        if city in t:
            return xy
    return None


def _dist(a, b) -> float:
    """두 좌표 사이 거리(km, 대략)"""
    dy = (a[0] - b[0]) * 111.0
    dx = (a[1] - b[1]) * 111.0 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dx, dy)


def nearest_name(point, city_word: str = "") -> str:
    """좌표에서 가장 가까운 동네 이름 (같은 도시 안에서)"""
    names = [n for n in PLACES if not city_word or city_word in n] or list(PLACES)
    return min(names, key=lambda n: _dist(PLACES[n], point))


def meet_area(user_region: str, members: list[dict]) -> dict:
    """사용자 + 직접 오는 참가자들의 가운데 동네. 온라인 참가자는 빼고 계산한다.
    반환: {"name": "제주시 오라동", "lat":.., "lng":.., "from": ["아라동", ...]} / 위치를 하나도 모르면 {}"""
    pts, names = [], []
    me = locate(user_region or "제주시")
    if me:
        pts.append(me)
        names.append("나")
    for m in members or []:
        if m.get("mode") == "온라인":
            continue
        p = locate(m.get("region", ""))
        if p:
            pts.append(p)
            names.append(m.get("display_name", "?"))
    if not pts:
        return {}
    mid = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    city = next((c for c in ("제주", "서울", "부산", "인천") if c in (user_region or "제주")), "")
    if city == "제주" and "서귀포" in (user_region or ""):
        city = "서귀포"
    name = nearest_name(mid, city)
    return {"name": name, "lat": round(mid[0], 4), "lng": round(mid[1], 4), "from": names}


def pick_nearest_place(area: dict, places: list[dict]):
    """찾은 장소(kind=장소) 중 가운데 지점에서 가장 가까운 곳. 동네를 알 수 없는 장소는 비교하지 않는다."""
    if not area:
        return None
    mid = (area["lat"], area["lng"])
    best = None
    for it in places or []:
        p = locate(f"{it.get('title', '')} {it.get('place', '')}")
        if p is None:
            continue
        d = _dist(mid, p)
        if best is None or d < best[0]:
            best = (d, it)
    return {"title": best[1].get("title", ""), "km": round(best[0], 1)} if best else None
