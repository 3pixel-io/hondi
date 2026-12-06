# 단위 테스트 공통 준비
# - hondi/__init__.py 가 agent.py(모델·MCP 연결)를 불러오므로, 테스트는 모듈 파일을 하나씩 직접 불러온다.
# - 라이브러리가 없는 환경(예: CI)에서도 돌도록, 없을 때만 빈 모듈로 대신한다.
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _stub(name: str, **attrs):
    mod = sys.modules.get(name) or types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


def _have(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


if not _have("google.genai"):
    class _Part:
        def __init__(self, text=""):
            self.text = text

    class _Content:
        def __init__(self, role="model", parts=None):
            self.role, self.parts = role, parts or []
    _stub("google")
    _stub("google.genai", types=types.SimpleNamespace(Content=_Content, Part=_Part))
if not _have("google.adk"):
    _stub("google.adk")
    _stub("google.adk.agents", BaseAgent=object)
    _stub("google.adk.events", Event=object, EventActions=object)
if not _have("httpx"):
    _stub("httpx", Response=object)
try:  # 혼디는 mcp 1.x(FastMCP)를 쓴다. 없거나 2.x면 빈 모듈로 대신한다
    from mcp.server.fastmcp import FastMCP as _RealFastMCP  # noqa: F401
    _need_mcp_stub = False
except Exception:  # noqa: BLE001
    _need_mcp_stub = True
if _need_mcp_stub:
    class _FastMCP:
        def __init__(self, *a, **k):
            pass

        def tool(self):
            return lambda f: f

        def run(self):
            pass
    _stub("mcp")
    _stub("mcp.server")
    _stub("mcp.server.fastmcp", FastMCP=_FastMCP)

# hondi 패키지는 __init__ 없이 빈 패키지로 등록 (상대 import만 되게)
_pkg = types.ModuleType("hondi")
_pkg.__path__ = [str(ROOT / "hondi")]
sys.modules["hondi"] = _pkg


def load(module: str, path: str):
    """'hondi.scheduling' 같은 이름으로 파일 하나를 불러온다."""
    if module in sys.modules and getattr(sys.modules[module], "__file__", None):
        return sys.modules[module]
    spec = importlib.util.spec_from_file_location(module, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module] = mod
    spec.loader.exec_module(mod)
    return mod


class Ctx:
    """ADK의 callback_context / tool_context 대신 쓰는 아주 작은 가짜 (state만 있음)."""
    def __init__(self, state=None):
        self.state = state or {}
