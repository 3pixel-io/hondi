# 혼디 Cloud Run 이미지: 혼디 웹 앱(server.py + web/)으로 에이전트를 띄운다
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
# 혼디 웹 앱 (server.py: 화면 web/ + API). adk web 개발 화면은 쓰지 않는다.
CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
