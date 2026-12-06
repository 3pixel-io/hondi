# 한국 날짜 (서버가 UTC로 돌거나 며칠씩 켜져 있어도 '오늘'이 어긋나지 않게, 쓸 때마다 계산)
import datetime

KST = datetime.timezone(datetime.timedelta(hours=9))   # 한국은 서머타임이 없어 고정 오프셋이면 충분
DAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


def today_kst() -> datetime.date:
    return datetime.datetime.now(KST).date()


def today_label() -> str:
    """지시문용: 2026-12-05 (토)"""
    d = today_kst()
    return f"{d.isoformat()} ({DAYS_KO[d.weekday()]})"
