# 혼디 Cloud Run 이미지: adk web 화면으로 혼디 에이전트를 띄운다
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Seoul

# 시간대 데이터 (없으면 TZ가 무시되어 날짜가 미국 기준으로 계산됨)
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 캘린더 OAuth 토큰은 이미지에 넣지 않는다.
# Cloud Run이 Secret Manager 비밀을 /app/.secrets/workspace_token.json 으로 붙여 준다 (deploy.ps1 참고).
# 쓰기 요청(대화 만들기 등)은 허용한 주소에서 연 화면만 받는다.
#  - http://localhost:8080 : gcloud run services proxy 로 열 때
#  - HONDI_PUBLIC_ORIGIN   : 서비스 주소 (deploy.ps1이 넣어 줌)
CMD ["sh", "-c", "adk web --host 0.0.0.0 --port ${PORT:-8080} --allow_origins http://localhost:8080 --allow_origins ${HONDI_PUBLIC_ORIGIN:-http://localhost:8080} /app"]
