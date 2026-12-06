# 대체 모델이 이 프로젝트에서 되는지 한 번 확인한다: uv run python check_model.py gemini-3.5-flash-lite
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai

load_dotenv(Path(__file__).parent / "hondi" / ".env")
model = sys.argv[1] if len(sys.argv) > 1 else "gemini-3.5-flash-lite"
client = genai.Client()
try:
    r = client.models.generate_content(model=model, contents="한 단어로 답해: 제주의 섬 이름")
    print("OK", model, "→", (r.text or "").strip()[:40])
except Exception as e:  # noqa: BLE001
    print("FAIL", model, "→", str(e)[:300])
