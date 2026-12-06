# 혼디 하위 에이전트 출력 스키마 (디자인 시스템 PRD 9장의 type과 맞춘다)
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Profile(BaseModel):
    """type: profile_summary"""
    interests: list[str] = Field(description="사용자가 말한 관심사. 지어내지 않는다")
    level: Optional[str] = Field(default=None, description="입문/중급/고급. 말하지 않았으면 null")
    region: Optional[str] = Field(default=None, description="예: 제주시, 인천 부평구, 서울 마포구. 말하지 않았으면 null")
    availability: list[str] = Field(default_factory=list, description="예: ['평일 저녁']")
    recurring: Optional[str] = Field(default=None, description="예: 매주. 말하지 않았으면 null")
    goal: Optional[str] = Field(default=None, description="모임으로 이루고 싶은 것 한 줄")
    missing: list[str] = Field(default_factory=list, description="꼭 필요한데 빠진 항목 (region, availability 중)")


class Opportunity(BaseModel):
    kind: Literal["모임", "행사", "장소", "무관"]
    title: str
    date: Optional[str] = Field(default=None, description="YYYY-MM-DD. 정기 모임·장소는 null 가능")
    place: Optional[str] = None
    in_jeju: bool = Field(description="사용자 지역(없으면 제주시) 안에서 열리거나 그 지역에 있는가 (이름은 예전 그대로)")
    is_regular: bool = Field(description="매주·매월처럼 정기적으로 모이는가")
    summary: str = Field(description="한 줄 설명")
    source_id: Optional[str] = Field(default=None, description="그 항목 문장 끝에 붙은 출처 번호 하나 (예: e2). 없으면 null")


class Opportunities(BaseModel):
    """type: opportunities"""
    items: list[Opportunity] = Field(description="관련 있는 것 최대 6개")
    regular_meetup_count: int = Field(description="items 중 kind=모임 이고 is_regular=true 인 개수")
    judgement: str = Field(description="한 줄 판단. 예: 행사는 가끔 있지만 매주 모이는 정기 스터디는 없다")
