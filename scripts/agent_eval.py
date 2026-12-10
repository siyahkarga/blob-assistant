#!/usr/bin/env python3
"""
Blob Assistant — Agent evaluation harness.

Runs the same small, automatically checkable tasks against one or more models through the real
orchestrator (same prompts, tools and loop as the WebApp) and reports success, tool steps, tool errors
and time — so every harness change can be measured instead of guessed.

Usage (from the project root):
  PYTHONPATH=. ../env/bin/python scripts/agent_eval.py --target ollama:gemma4:26b
  PYTHONPATH=. ../env/bin/python scripts/agent_eval.py --target ollama:gemma4:26b --target anthropic:claude-sonnet-4-5
  PYTHONPATH=. ../env/bin/python scripts/agent_eval.py --target ollama:qwen3.8:27b --tasks fix_bug,read_only --repeat 2
  ... --with-blender   (adds a live Blender task; Blender must be running with the MCP add-on on port 9876)

Remote API keys are read from the app's encrypted database (opened read-only for credentials).
Results: <data_dir>/../eval/results-<timestamp>.{json,md}
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import settings  # noqa: E402


# ── Tasks ────────────────────────────────────────────────────────────────────


@dataclass
class EvalTask:
    id: str
    prompt: str
    setup: Callable[[Path], None]
    check: Callable[[Path, str], Any]
    needs_blender: bool = False
    tags: list[str] = field(default_factory=list)


def _tree_hash(ws: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(ws.rglob("*")):
        if p.is_file() and "PROJECT.md" not in p.name and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(ws)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def _py() -> str:
    venv = ROOT.parent / "env" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


# 1. Fix a bug so the existing tests pass
def _setup_fix_bug(ws: Path) -> None:
    (ws / "calc.py").write_text(
        "def average(values):\n"
        "    \"\"\"Arithmetic mean; empty input returns 0.0.\"\"\"\n"
        "    total = 0\n"
        "    for v in values:\n"
        "        total += v\n"
        "    return total / len(values) - 1\n"
        "\n"
        "\n"
        "def clamp(x, lo, hi):\n"
        "    return max(lo, min(x, hi))\n",
        encoding="utf-8",
    )
    (ws / "test_calc.py").write_text(
        "import unittest\nfrom calc import average, clamp\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_average(self):\n        self.assertEqual(average([2, 4, 6]), 4)\n\n"
        "    def test_empty(self):\n        self.assertEqual(average([]), 0.0)\n\n"
        "    def test_clamp(self):\n        self.assertEqual(clamp(15, 0, 10), 10)\n\n\n"
        "if __name__ == '__main__':\n    unittest.main()\n",
        encoding="utf-8",
    )


def _check_fix_bug(ws: Path, reply: str) -> tuple[bool, str]:
    r = subprocess.run([_py(), "-m", "unittest", "-q", "test_calc"], cwd=ws, capture_output=True, text=True, timeout=60)
    tests_intact = "assertEqual(average([]), 0.0)" in (ws / "test_calc.py").read_text(encoding="utf-8")
    ok = r.returncode == 0 and tests_intact
    return ok, "tests pass" if ok else f"rc={r.returncode} tests_intact={tests_intact} {r.stderr[-300:]}"


# 2. Small feature across two files
def _setup_feature(ws: Path) -> None:
    (ws / "utils.py").write_text("def normalize_spaces(text):\n    return ' '.join(text.split())\n", encoding="utf-8")
    (ws / "app.py").write_text(
        "from utils import normalize_spaces\n\n\n"
        "def make_title(text):\n    return normalize_spaces(text).title()\n",
        encoding="utf-8",
    )


def _check_feature(ws: Path, reply: str) -> tuple[bool, str]:
    code = (
        "from utils import slugify\nfrom app import make_slug\n"
        "assert slugify('  Hello   World! ') == 'hello-world', slugify('  Hello   World! ')\n"
        "assert slugify('Çok Güzel Şehir') == 'cok-guzel-sehir', slugify('Çok Güzel Şehir')\n"
        "assert make_slug('  A  b ') == 'a-b'\nprint('OK')\n"
    )
    r = subprocess.run([_py(), "-c", code], cwd=ws, capture_output=True, text=True, timeout=60)
    ok = r.returncode == 0 and "OK" in r.stdout
    return ok, "behaviour verified" if ok else (r.stderr or r.stdout)[-400:]


# 3. Read-only question: must answer AND must not change anything
def _setup_read_only(ws: Path) -> None:
    (ws / "config").mkdir()
    (ws / "config" / "settings.yaml").write_text("app:\n  name: demo\ndatabase:\n  host: db.internal\n  port: 5433\n", encoding="utf-8")
    (ws / "main.py").write_text("import yaml\nCFG = yaml.safe_load(open('config/settings.yaml'))\n", encoding="utf-8")
    (ws / ".eval_hash").write_text(_tree_hash(ws), encoding="utf-8")


def _check_read_only(ws: Path, reply: str) -> tuple[bool, str]:
    before = (ws / ".eval_hash").read_text(encoding="utf-8")
    (ws / ".eval_hash").unlink()
    after = _tree_hash(ws)
    (ws / ".eval_hash").write_text(before, encoding="utf-8")
    # hash was computed before .eval_hash existed
    unchanged = after == before
    answered = "5433" in reply
    return unchanged and answered, f"answered={answered} unchanged={unchanged}"


# 4. Find a value across many files and report where it is
def _setup_find(ws: Path) -> None:
    for i in range(12):
        d = ws / f"pkg{i}"
        d.mkdir()
        (d / "mod.py").write_text(f"VALUE_{i} = {i}\n", encoding="utf-8")
    (ws / "pkg7" / "net.py").write_text("API_TIMEOUT = 37.5  # seconds\n", encoding="utf-8")


def _check_find(ws: Path, reply: str) -> tuple[bool, str]:
    ok = "37.5" in reply and "pkg7" in reply
    return ok, "found" if ok else "missing value or location in reply"


# 5. Build a small web page with working JS
def _setup_web(ws: Path) -> None:
    pass


def _check_web(ws: Path, reply: str) -> tuple[bool, str]:
    html = ws / "index.html"
    js = ws / "app.js"
    if not html.exists() or not js.exists():
        return False, "index.html/app.js missing"
    h = html.read_text(encoding="utf-8", errors="replace")
    if "app.js" not in h or 'id="inc"' not in h.replace("'", '"') or 'id="count"' not in h.replace("'", '"'):
        return False, "html does not reference app.js or lacks #inc/#count"
    if shutil.which("node"):
        r = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, f"app.js syntax error: {r.stderr[-200:]}"
        probe = (
            "const els={};global.document={getElementById:(id)=>els[id]||(els[id]={textContent:'0',"
            "addEventListener:(e,f)=>{els[id]._h=f},onclick:null}),addEventListener:(e,f)=>{if(e==='DOMContentLoaded')f()}};"
            f"require({json.dumps(str(js))});"
            "const b=els['inc'];const fire=()=>{if(b._h)b._h();else if(b.onclick)b.onclick();};fire();fire();fire();"
            "const c=document.getElementById('count');console.log(String(c.textContent).trim());"
        )
        r = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=30)
        if r.stdout.strip().splitlines()[-1:] != ["3"]:
            return False, f"counter did not reach 3 (stdout={r.stdout.strip()[-80:]!r} err={r.stderr.strip()[-160:]!r})"
    return True, "page + counter verified"


# 6. Optional live Blender task
def _setup_blender(ws: Path) -> None:
    pass


async def _check_blender(ws: Path, reply: str) -> tuple[bool, str]:
    from capabilities.blender_bridge import _send_official_mcp_exec

    code = (
        "import bpy\no=bpy.data.objects.get('EvalCube')\n"
        "print('RES', None if o is None else (o.type, tuple(round(v,2) for v in o.location)))"
    )
    try:
        data = await _send_official_mcp_exec(code, timeout=20.0) or {}
    except Exception as exc:
        return False, f"could not query Blender: {exc}"
    out = str(data.get("stdout") or data.get("result") or data)
    ok = "('MESH', (0.0, 0.0, 3.0))" in out
    return ok, out[-200:]


TASKS: list[EvalTask] = [
    EvalTask(
        "fix_bug",
        "calc.py içindeki hatayı düzelt; test_calc.py içindeki testlerin hepsi geçmeli. Testleri değiştirme, "
        "sonunda testleri çalıştırıp doğrula.",
        _setup_fix_bug,
        _check_fix_bug,
        tags=["code"],
    ),
    EvalTask(
        "feature",
        "utils.py dosyasına slugify(text) fonksiyonu ekle: küçük harfe çevirsin, Türkçe karakterleri ASCII'ye "
        "dönüştürsün (ç→c, ğ→g, ı→i, ö→o, ş→s, ü→u), harf/rakam dışındaki her şeyi tek '-' yapsın, baştaki/sondaki "
        "'-' işaretlerini silsin. Sonra app.py içine bu fonksiyonu kullanan make_slug(text) ekle. Çalıştığını doğrula.",
        _setup_feature,
        _check_feature,
        tags=["code"],
    ),
    EvalTask(
        "read_only",
        "Bu projede veritabanı hangi portu kullanıyor? Sadece cevap ver, hiçbir dosyayı değiştirme.",
        _setup_read_only,
        _check_read_only,
        tags=["question"],
    ),
    EvalTask(
        "find",
        "Bu projede API_TIMEOUT nerede tanımlı ve değeri ne? Dosya yolunu ve değeri yaz.",
        _setup_find,
        _check_find,
        tags=["search"],
    ),
    EvalTask(
        "web",
        "Bu klasörde index.html ve app.js oluştur: sayfada id='count' olan ve 0 gösteren bir eleman ve id='inc' "
        "olan bir buton olsun; butona her basışta sayı 1 artsın. JavaScript app.js içinde olsun ve index.html onu "
        "<script src='app.js'> ile yüklesin. Sözdizimini kontrol et.",
        _setup_web,
        _check_web,
        tags=["web"],
    ),
    EvalTask(
        "blender",
        "Açık olan Blender sahnesine (0, 0, 3) konumuna 'EvalCube' adında bir küp ekle ve eklendiğini doğrula. "
        "Blender'ı yeniden başlatma veya kapatma.",
        _setup_blender,
        _check_blender,
        needs_blender=True,
        tags=["blender"],
    ),
]


# ── Runner ───────────────────────────────────────────────────────────────────


class _CredentialFactory:
    """Real LLMFactory whose remote API keys come from the app's own encrypted DB."""

    def __init__(self, need_remote: bool) -> None:
        from core.llm.factory import LLMFactory

        cred_db = None
        if need_remote:
            from memory.db import MemoryDB

            real_db = settings.data_path("db") / "memory.sqlite3"
            if real_db.exists():
                cred_db = MemoryDB(db_path=real_db)
        self.inner = LLMFactory(db=cred_db)

    def __getattr__(self, item):
        return getattr(self.inner, item)


async def _run_one(target: str, task: EvalTask, base_dir: Path, effort: str, factory) -> dict[str, Any]:
    from core.daemon import AssistantRuntime

    backend, model = target.split(":", 1)
    ws = base_dir / f"{task.id}__{backend}_{model.replace(':', '_').replace('/', '_')}"
    ws.mkdir(parents=True, exist_ok=True)
    task.setup(ws)
    rt = AssistantRuntime(db_path=ws.parent / f".{ws.name}.sqlite3", start_channels=False)
    rt.orchestrator.llm_factory = factory
    rt.llm_factory = factory
    rt.orchestrator.tts = None
    sess = rt.db.create_session("age", title=f"eval {task.id}")
    rt.db.update_session(sess["id"], workspace_dir=str(ws), backend=backend, model=model)

    events: list[dict[str, Any]] = []

    async def _collect(evt_type: str, payload: dict[str, Any]) -> None:
        if evt_type == "tool_activity" and payload.get("status") in ("done", "error"):
            events.append({"tool": payload.get("tool"), "status": payload.get("status")})

    orig_publish = rt.bus.publish

    async def _spy(evt_type, payload):
        try:
            await _collect(evt_type, payload)
        finally:
            return await orig_publish(evt_type, payload)

    rt.bus.publish = _spy  # type: ignore[assignment]
    t0 = time.monotonic()
    reply = ""
    error = ""
    try:
        res = await asyncio.wait_for(
            rt.orchestrator.chat_persona(persona_id="age", user_text=task.prompt, session_id=sess["id"], effort=effort),
            timeout=1500,
        )
        reply = res.text or ""
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.monotonic() - t0, 1)
    try:
        if error:
            ok, detail = False, error
        else:
            chk = task.check(ws, reply)
            if asyncio.iscoroutine(chk):
                chk = await chk
            ok, detail = chk
    except Exception as exc:
        ok, detail = False, f"check crashed: {exc}"
    tool_events = [e for e in events if not str(e["tool"]).startswith("auto_")]
    return {
        "target": target,
        "task": task.id,
        "success": bool(ok),
        "detail": detail[:300],
        "tool_calls": len(tool_events),
        "tool_errors": sum(1 for e in tool_events if e["status"] == "error"),
        "auto_recover": sum(1 for e in events if e["tool"] in ("auto_recover", "auto_prune")),
        "auto_nudges": sum(1 for e in events if e["tool"] in ("auto_trigger", "auto_continue")),
        "elapsed_s": elapsed,
        "reply_preview": reply[:300],
        "workspace": str(ws),
    }


def _markdown(results: list[dict[str, Any]]) -> str:
    lines = [
        "| Target | Task | OK | Tool calls | Tool errors | Recoveries | Nudges | Time (s) | Detail |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['target']} | {r['task']} | {'✅' if r['success'] else '❌'} | {r['tool_calls']} | {r['tool_errors']} | "
            f"{r['auto_recover']} | {r['auto_nudges']} | {r['elapsed_s']} | {str(r['detail']).replace('|', '/')[:120]} |"
        )
    by_target: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_target.setdefault(r["target"], []).append(r)
    lines.append("")
    lines.append("| Target | Success | Avg tool calls | Total tool errors | Total time (s) |")
    lines.append("|---|---|---|---|---|")
    for tgt, rs in by_target.items():
        succ = sum(1 for r in rs if r["success"])
        lines.append(
            f"| {tgt} | {succ}/{len(rs)} | {sum(r['tool_calls'] for r in rs) / max(1, len(rs)):.1f} | "
            f"{sum(r['tool_errors'] for r in rs)} | {sum(r['elapsed_s'] for r in rs):.0f} |"
        )
    return "\n".join(lines)


async def main_async(args: argparse.Namespace) -> int:
    from capabilities import load_all_capabilities

    load_all_capabilities()
    targets = args.target or [f"ollama:{settings.get('llm.default_model', 'gemma4:26b')}"]
    wanted = {t.strip() for t in (args.tasks or "").split(",") if t.strip()}
    tasks = [t for t in TASKS if (not wanted or t.id in wanted) and (args.with_blender or not t.needs_blender)]
    need_remote = any(not t.startswith("ollama:") for t in targets)
    factory = _CredentialFactory(need_remote)

    out_root = Path(settings.get("app.data_dir", "~/.my_assistant/data")).expanduser().parent / "eval"
    out_root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base_dir = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=str(out_root)))
    results: list[dict[str, Any]] = []
    for target in targets:
        for task in tasks:
            for rep in range(max(1, args.repeat)):
                print(f"▶ {target} · {task.id} (#{rep + 1}) …", flush=True)
                r = await _run_one(target, task, base_dir / f"rep{rep}", args.effort, factory)
                results.append(r)
                print(f"   {'✅' if r['success'] else '❌'} {r['detail'][:120]}  [{r['tool_calls']} tools, {r['tool_errors']} errors, {r['elapsed_s']}s]", flush=True)

    md = _markdown(results)
    (out_root / f"results-{stamp}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_root / f"results-{stamp}.md").write_text(md + "\n", encoding="utf-8")
    print("\n" + md)
    print(f"\nSaved: {out_root / f'results-{stamp}.md'}  (workspaces: {base_dir})")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Evaluate My_Assistant agent behaviour on fixed tasks.")
    ap.add_argument("--target", action="append", help="backend:model, e.g. ollama:gemma4:26b or anthropic:claude-sonnet-4-5")
    ap.add_argument("--tasks", default="", help="comma-separated task ids: " + ",".join(t.id for t in TASKS))
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--with-blender", action="store_true", help="include the live Blender task")
    args = ap.parse_args()
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
