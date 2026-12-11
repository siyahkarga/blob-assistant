"""
Blob Assistant — Context-Isolated Parallel Subagents (`spawn_subagent`, `spawn_subagents_parallel`).

Lets the primary Agent delegate deep codebase exploration, code review, or focused subtasks
to independent mini-agents with their own isolated message history — keeping the main chat
context window clean and supporting parallel fan-out!
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from capabilities.registry import ToolContext, registry, tool, tool_requires_approval

log = logging.getLogger("my_assistant.subagents")

_RESEARCH_TOOLS = {
    "list_dir", "read_file", "search_files", "glob_files", "grep_code",
    "get_file_outline", "git_tool", "verify_code", "web_search", "fetch_url",
    "discover_app_api", "query_app_schema", "browser_snapshot", "get_app_playbook",
}
_CODE_TOOLS = _RESEARCH_TOOLS | {
    "write_file", "append_file", "patch_file", "multi_edit_file", "file_ops", "run_shell",
    "git_write", "process_manager",
}
_BLENDER_TOOLS = _RESEARCH_TOOLS | {
    "blender_open", "blender_scene_info", "blender_inspect_addons",
    "blender_exec_python", "blender_viewport_capture", "blender_verify_animation", "blob_matter_action",
}


async def _run_isolated_subagent(
    *,
    name: str,
    task: str,
    focus: str,
    max_steps: int,
    ctx: ToolContext,
) -> dict[str, Any]:
    t0 = time.monotonic()
    focus_clean = (focus or "research").strip().lower()
    # Auto-upgrade subagent focus to `blender` if a local model wrongly passed `focus='code'` for a Blender/Blob Matter task!
    task_low = (task or "").lower()
    if focus_clean in ("code", "research") and any(k in task_low for k in ("blender", "bpy.", "blob_matter", "blob matter", "live fracture", "pre fracture", "moonpivot")):
        focus_clean = "blender"
    # PLAN mode / read-only turns: subagents may only research, never change anything
    if (getattr(ctx, "permission_mode", "") or "").strip().lower() == "plan" and focus_clean not in ("research", "review"):
        focus_clean = "research"
    if focus_clean == "code":
        allowed_names = _CODE_TOOLS
    elif focus_clean in ("blender", "3d", "scene"):
        allowed_names = _BLENDER_TOOLS
    else:
        allowed_names = _RESEARCH_TOOLS
    # Prevent recursive subagent explosions
    allowed_names = allowed_names - {"spawn_subagent", "spawn_subagents_parallel"}

    all_specs = registry.list_tools(["files", "shell", "web", "mcp", "browser", "blender", "desktop"])
    sub_tools = [s.to_ollama_schema() for s in all_specs if s.name in allowed_names]

    # Always prefer the parent chat's exact active (backend, model) — never silently downgrade to local default!
    backend_name = (getattr(ctx, "active_backend", "") or "").strip()
    model_name = (getattr(ctx, "active_model", "") or "").strip()
    if not model_name and ctx.db and ctx.scope:
        sid = ctx.scope.split(":s:", 1)[1] if ":s:" in ctx.scope else (ctx.scope.split("::", 1)[1] if "::" in ctx.scope else "")
        if sid:
            try:
                srow = ctx.db.get_session(sid)
                if srow and srow.get("model"):
                    backend_name = (srow.get("backend") or "ollama").strip()
                    model_name = (srow.get("model") or "").strip()
            except Exception:
                pass
    if not model_name:
        from core.personas import PersonaManager
        try:
            pm = PersonaManager()
            ap = pm.get("age")
            backend_name = backend_name or ap.backend
            model_name = ap.model
        except Exception:
            backend_name = backend_name or "ollama"

    backend = ctx.llm_factory.get(backend_name or "ollama", model=model_name or None)
    eff_model_label = model_name or getattr(backend, "model", "unknown")
    ws_note = f"Active workspace folder: `{ctx.workspace_dir}`" if ctx.workspace_dir else "No workspace selected."
    mode_note = (
        "You are a focused Blender/3D Subagent with live Blender & Blob Matter tools. Inspect before mutating and verify results."
        if focus_clean in ("blender", "3d", "scene")
        else (
            "You are a focused Coding Subagent. Do the work yourself with tool calls (write/patch files, run commands) "
            "and verify with `verify_code` or a real run. Never just return code for someone else to run."
            if focus_clean == "code"
            else "You are a READ-ONLY Research/Review Subagent. Do NOT modify files."
        )
    )
    lang_code = (getattr(ctx, "target_lang", "") or "tr").strip().lower()
    lang_rule = (
        "Reply STRICTLY in Turkish (matching the user/task language)."
        if lang_code == "tr"
        else f"Reply STRICTLY in the same language as the assigned task (`{lang_code}`)."
    )
    is_blender_sub = focus_clean in ("blender", "3d", "scene")
    pb_block = ""
    if is_blender_sub:
        try:
            from core.playbooks import format_playbook_for_prompt, match_playbooks

            pbs = match_playbooks(task, workspace_dir=ctx.workspace_dir or "", check_live=True)
            if pbs:
                pb_block = "\n\n" + "\n\n".join(format_playbook_for_prompt(p, compact=(backend_name == "ollama")) for p in pbs[:2])
        except Exception:
            pass
    grounding_rules = (
        "STRICT 3D / SIMULATION GROUNDING RULES:\n"
        "- Execute real Blender/addon tool calls (`blender_exec_python`, `blob_matter_action`, `blender_verify_animation`) DIRECTLY — NEVER stop to ask the user for approval ('lütfen onay verin')! Never return a script as text instead of running it.\n"
        "- Check unfamiliar bpy APIs with `blender_api_docs` before using them.\n"
        "- If you are unsure about a Blender 5.x API or simulation technique (or hit an error once), call `web_search` or `blob_matter_action(action='describe')` instead of retrying broken code.\n"
        "- For orbiting motion, use a Pivot Empty with real rotation keyframes (NOT a 3-unit linear slide!). Remember Blender 5.x removed `action.fcurves` (use `act.layers -> strips -> channelbags -> fcurves`).\n"
        "- After modifying or baking any animation/simulation, call `blender_verify_animation` to verify REAL movement, orbit angle, collision, and fracture across frames.\n"
        f"- {lang_rule}\n"
        "- Report exact verified numbers (objects, keyframes, orbit degrees, piece count, errors)."
        if is_blender_sub
        else (
            "STRICT GROUNDING RULES:\n"
            "- Answer EVERY single question or sub-item in the assigned task — do NOT skip any part.\n"
            "- NEVER guess or assume how code works without reading it first with `read_file` / `grep_code`.\n"
            "- Cite exact `file:line` references for EVERY technical claim. If you didn't read a file, say so explicitly.\n"
            f"- {lang_rule}\n"
            "- Return a structured, high-signal report directly answering the task."
        )
    )
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                f"You are Subagent `{name}` running on model `{eff_model_label}` inside Blob Assistant.\n"
                f"{mode_note}\n{ws_note}\n"
                f"{grounding_rules}{pb_block}"
            ),
        },
        {"role": "user", "content": task.strip()},
    ]

    steps_run = 0
    tools_used: list[str] = []
    cap_steps = max(2, min(14, int(max_steps or 8)))
    perm_mode = getattr(ctx, "permission_mode", "auto") or "auto"
    approvals = getattr(ctx, "approvals", None)
    pid = ctx.persona_id or "age"
    sid = ""
    if ctx.scope and ":s:" in ctx.scope:
        sid = ctx.scope.split(":s:", 1)[1]

    def _trace(evt: dict[str, Any]) -> None:
        try:
            from core.orchestrator import append_trace_log

            append_trace_log(
                persona_id=pid,
                session_id=sid or None,
                workspace_dir=ctx.workspace_dir or "",
                event={"kind": "subagent_tool", **evt},
            )
        except Exception:
            pass

    start_evt = {
        "persona_id": pid,
        "session_id": sid or "default",
        "subagent": name,
        "step": 0,
        "tool": f"subagent:{name}",
        "args": {"model": eff_model_label, "focus": focus_clean, "task": task[:160]},
        "status": "running",
    }
    if ctx.bus:
        try:
            await ctx.bus.publish("tool_activity", start_evt)
        except Exception:
            pass
    _trace(start_evt)

    import inspect as _insp
    real_backend = getattr(backend, "_inner", backend)
    real_params = _insp.signature(real_backend.chat).parameters
    supports_progress = "progress_callback" in real_params
    supports_effort = "effort" in real_params
    is_local_sub = (backend_name or "ollama").strip().lower() == "ollama"

    from core.llm.model_profiles import context_window_for, tool_output_budget_chars
    from core.orchestrator import _fit_tool_output, _prune_inflight_messages

    sub_ctx_window = context_window_for(backend_name or "ollama", model_name)
    sub_budget_tokens = int(sub_ctx_window * (0.6 if is_local_sub else 0.7))
    sub_out_cap = tool_output_budget_chars(backend_name or "ollama", model_name)
    acted_nudged = False
    attempted_tool = False

    final_text = ""
    try:
        for _ in range(cap_steps):
            steps_run += 1
            _prune_inflight_messages(messages, sub_budget_tokens, keep_recent_tool_results=3)

            async def _on_sub_progress(prog: dict[str, Any], _s=steps_run):
                if ctx.bus:
                    try:
                        await ctx.bus.publish(
                            "agent_progress",
                            {
                                "persona_id": pid,
                                "session_id": sid or "default",
                                "subagent": name,
                                "step": _s,
                                "model": eff_model_label,
                                **prog,
                            },
                        )
                    except Exception:
                        pass

            call_kw: dict[str, Any] = {"tools": sub_tools, "temperature": 0.2}
            if supports_progress:
                call_kw["progress_callback"] = _on_sub_progress
            # Keep single-GPU local Ollama subagents fast & direct (`effort="low"` -> think=False)
            # so 3 subagents NEVER stall the GPU or overflow the parent's 16K context!
            if supports_effort and is_local_sub:
                call_kw["effort"] = "low"
            resp = await backend.chat(messages, **call_kw)
            sub_th = str(((resp.raw or {}).get("message") or {}).get("thinking") or "").strip()
            if sub_th and ctx.bus:
                await _on_sub_progress({"phase": "thinking", "thinking": sub_th[-1200:]})
            if not resp.tool_calls:
                # A code/Blender subagent that answers with text on its very first step did not do the job
                if focus_clean in ("code", "blender", "3d", "scene") and not attempted_tool and not acted_nudged and steps_run < cap_steps:
                    acted_nudged = True
                    messages.append({"role": "assistant", "content": resp.content or ""})
                    messages.append(
                        {
                            "role": "user",
                            "content": "[SYSTEM NOTICE] You returned text without calling any tool, so nothing was done. "
                            "Perform the task now with real tool calls, then verify the result.",
                        }
                    )
                    continue
                final_text = (resp.content or "").strip()
                break

            attempted_tool = True
            messages.append(
                {
                    "role": "assistant",
                    "content": resp.content or "",
                    "tool_calls": [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments},
                        }
                        for tc in resp.tool_calls
                    ],
                }
            )
            for tc in resp.tool_calls:
                tool_label = f"[{name}] {tc.name}"
                run_evt = {
                    "persona_id": pid,
                    "session_id": sid or "default",
                    "subagent": name,
                    "step": steps_run,
                    "tool": tool_label,
                    "args": tc.arguments if isinstance(tc.arguments, dict) else {},
                    "status": "running",
                }
                if ctx.bus:
                    try:
                        await ctx.bus.publish("tool_activity", run_evt)
                    except Exception:
                        pass
                res_kind = "text"
                if tc.name not in allowed_names:
                    res_text = f"🚫 Subagent `{name}` cannot call `{tc.name}`."
                    res_kind = "error"
                else:
                    # Unified Security Approval Gate — subagents can NEVER bypass dangerous/manual checks!
                    needs_ok, reason = tool_requires_approval(tc.name, tc.arguments, perm_mode, ctx)
                    if needs_ok:
                        if approvals is None:
                            res_text = f"🚫 Blocked by approval policy (no interactive approval gate available): {reason}"
                            res_kind = "error"
                        else:
                            approved = await approvals.request_approval(
                                pid,
                                tc.name,
                                tc.arguments,
                                reason=f"[Subagent `{name}`] {reason}",
                            )
                            if not approved:
                                res_text = "🚫 User rejected this subagent action or approval timed out."
                                res_kind = "error"
                            else:
                                tools_used.append(tc.name)
                                tr = await registry.execute(tc.name, tc.arguments, ctx)
                                res_text = _fit_tool_output(tr.to_llm_string(), sub_out_cap)
                                res_kind = tr.kind
                    else:
                        tools_used.append(tc.name)
                        tr = await registry.execute(tc.name, tc.arguments, ctx)
                        res_text = _fit_tool_output(tr.to_llm_string(), sub_out_cap)
                        res_kind = tr.kind

                done_sub_evt = {
                    "persona_id": pid,
                    "session_id": sid or "default",
                    "subagent": name,
                    "step": steps_run,
                    "tool": tool_label,
                    "args": tc.arguments if isinstance(tc.arguments, dict) else {},
                    "status": "error" if res_kind == "error" else "done",
                    "preview": res_text[:3500],
                }
                if ctx.bus:
                    try:
                        await ctx.bus.publish("tool_activity", done_sub_evt)
                    except Exception:
                        pass
                _trace(done_sub_evt)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "name": tc.name,
                        "content": res_text,
                    }
                )
        if not final_text:
            wrap_hint = (
                "Summarize ALL verified 3D/simulation results now (objects, coordinates, orbit angle, piece count, errors)."
                if is_blender_sub
                else "Summarize ALL findings now answering every part of the task with exact file:line references."
            )
            messages.append({"role": "user", "content": wrap_hint})
            resp_end = await backend.chat(messages, tools=None, temperature=0.2)
            final_text = (resp_end.content or "").strip()
    except Exception as exc:
        final_text = f"❌ Subagent `{name}` failed: {exc}"

    elapsed = round(time.monotonic() - t0, 1)
    finish_evt = {
        "persona_id": pid,
        "session_id": sid or "default",
        "subagent": name,
        "step": steps_run,
        "tool": f"subagent:{name}",
        "status": "error" if final_text.startswith("❌") else "done",
        "preview": f"[{eff_model_label} · {steps_run} adım · {elapsed}s] {final_text[:800]}",
    }
    if ctx.bus:
        try:
            await ctx.bus.publish("tool_activity", finish_evt)
        except Exception:
            pass
    _trace(finish_evt)

    return {
        "name": name,
        "model": eff_model_label,
        "focus": focus_clean,
        "steps": steps_run,
        "tools_used": tools_used,
        "elapsed_s": elapsed,
        "report": final_text[:10000] or "(no output)",
    }


@tool(
    name="spawn_subagent",
    description=(
        "Start an isolated subagent with its own context and get back only its summary report, so your own context "
        "stays small. Good for exploring many files, architecture research or code review (focus='research'|'review'), "
        "a self-contained coding job (focus='code') or a Blender sub-task (focus='blender'). Give it a complete, "
        "self-contained task: it cannot see this conversation. On a local model subagents share the same GPU and run "
        "one after another — use them only for big read-only explorations, not for small steps."
    ),
    group="files",
    risk="safe",
    timeout=180,
    parameters={
        "task": {"type": "string", "description": "Complete, self-contained task description for the subagent", "required": True},
        "name": {"type": "string", "description": "Short role name (e.g. 'shader-analyst')"},
        "focus": {"type": "string", "description": "research (read-only, default) | review (read-only) | code (may edit files) | blender (live Blender/addon tools)"},
        "max_steps": {"type": "integer", "description": "Max tool steps (2-14, default 8)"},
    },
    keywords=["alt ajan", "subagent", "paralel", "araştır", "incele", "delegate", "review"],
)
async def spawn_subagent(
    task: str,
    name: str = "researcher",
    focus: str = "research",
    max_steps: int = 8,
    ctx: ToolContext | None = None,
) -> str:
    if not ctx or not ctx.llm_factory:
        return "❌ Subagent çalıştırmak için aktif LLM çalışma zamanı gerekli."
    res = await _run_isolated_subagent(
        name=(name or "researcher").strip()[:32],
        task=task,
        focus=focus,
        max_steps=max_steps,
        ctx=ctx,
    )
    return (
        f"🤖 **Subagent `{res['name']}`** [`{res['model']}`] ({res['focus']} · {res['steps']} adım · {res['elapsed_s']}s)\n"
        f"Araçlar: {', '.join(res['tools_used'][:14]) or 'yok'}\n\n"
        f"{res['report']}"
    )


@tool(
    name="spawn_subagents_parallel",
    description=(
        "Run up to 4 isolated subagents at the same time and merge their reports (finished reports are kept even if "
        "one times out). Each task must be complete and independent. With a remote model they really run in parallel; "
        "with a local model they queue on the same GPU, so prefer doing small tasks yourself."
    ),
    group="files",
    risk="safe",
    timeout=210,
    parameters={
        "tasks": {
            "type": "array",
            "description": "Paralel görev listesi: [{'name': 'mod1', 'task': '...', 'focus': 'research'|'code'|'blender'}]",
            "required": True,
        },
        "task": {"type": "string", "description": "Tek görev verilirse otomatik listeye çevrilir (opsiyonel yedek)"},
        "max_steps": {"type": "integer", "description": "Her alt ajan için maksimum adım (varsayılan 7)"},
        "per_agent_timeout": {"type": "integer", "description": "Her alt ajan için ayrı süre sınırı saniye (varsayılan 150)"},
    },
    keywords=["paralel", "alt ajanlar", "subagents", "fan-out", "araştırma", "çoklu"],
)
async def spawn_subagents_parallel(
    tasks: list[dict[str, Any]] | str | None = None,
    task: str = "",
    max_steps: int = 7,
    per_agent_timeout: int = 150,
    ctx: ToolContext | None = None,
) -> str:
    if not ctx or not ctx.llm_factory:
        return "❌ Subagent çalıştırmak için aktif LLM çalışma zamanı gerekli."
    if isinstance(tasks, str):
        try:
            parsed = json.loads(tasks)
            tasks = parsed if isinstance(parsed, list) else [{"name": "worker-1", "task": tasks}]
        except Exception:
            tasks = [{"name": "worker-1", "task": tasks}]
    if not tasks and task:
        tasks = [{"name": "worker-1", "task": task}]
    if not isinstance(tasks, list) or not tasks:
        return "❌ En az 1 görev içeren `tasks` listesi gerekli. Örnek: tasks=[{'name': 'a1', 'task': '...', 'focus': 'research'|'code'|'blender'}]"

    worker_cap = max(15, min(180, int(per_agent_timeout or 150)))

    async def _guarded(wname: str, wtask: str, wfocus: str) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(
                _run_isolated_subagent(
                    name=wname, task=wtask, focus=wfocus, max_steps=max_steps, ctx=ctx
                ),
                timeout=float(worker_cap),
            )
        except asyncio.TimeoutError:
            return {
                "name": wname,
                "model": getattr(ctx, "active_model", "") or "unknown",
                "focus": wfocus,
                "steps": 0,
                "tools_used": [],
                "elapsed_s": float(worker_cap),
                "report": f"⏱️ Subagent `{wname}` {worker_cap}s bireysel süre sınırını aştı (diğer alt ajanların sonuçları korundu).",
            }
        except Exception as exc:
            return {
                "name": wname,
                "model": getattr(ctx, "active_model", "") or "unknown",
                "focus": wfocus,
                "steps": 0,
                "tools_used": [],
                "elapsed_s": 0.0,
                "report": f"❌ Subagent `{wname}` hata verdi: {exc}",
            }

    specs_to_run: list[tuple[str, str, str]] = []
    for idx, item in enumerate(tasks[:4], 1):
        if isinstance(item, str):
            specs_to_run.append((f"worker-{idx}", item, "research"))
        elif isinstance(item, dict) and item.get("task"):
            w_task = str(item["task"])
            w_focus = str(item.get("focus") or "research").strip().lower()
            if w_focus in ("code", "research") and any(
                k in w_task.lower() for k in ("blender", "bpy.", "blob_matter", "blob matter", "live fracture", "pre fracture")
            ):
                w_focus = "blender"
            specs_to_run.append(
                (
                    str(item.get("name") or f"worker-{idx}")[:32],
                    w_task,
                    w_focus,
                )
            )
    if not specs_to_run:
        return "❌ Geçerli alt ajan görevi bulunamadı."

    # Shared live Blender scenes cannot be mutated concurrently without race conditions (e.g. worker 1 wiping worker 2's objects!).
    # Automatically pipeline `focus='blender'|'3d'|'scene'` workers sequentially, handing each stage's verified summary to the next!
    blender_foci = {"blender", "3d", "scene"}
    shared_blender_count = sum(1 for _, _, f in specs_to_run if f in blender_foci)
    if shared_blender_count >= 2:
        results = []
        prior_notes: list[str] = []
        for wname, wtask, wfocus in specs_to_run:
            enriched_task = wtask
            if prior_notes and wfocus in blender_foci:
                ctx_blob = "\n\n".join(prior_notes[-3:])[:2500]
                enriched_task = (
                    f"{wtask}\n\n"
                    f"[ÖNCEKİ AŞAMA ALT AJAN SONUÇLARI — mevcut Blender sahnesini sıfırlama, bunun üstüne inşa et!]\n{ctx_blob}"
                )
            res = await _guarded(wname, enriched_task, wfocus)
            results.append(res)
            prior_notes.append(f"• `{res['name']}` ({res['focus']}, {res['steps']} adım): {res['report'][:750]}")
        hdr = f"🤖 **Sıralı 3D Pipeline Alt Ajan Raporu ({len(results)} ajan — paylaşımlı Blender sahnesi korundu)**"
    else:
        results = await asyncio.gather(*[_guarded(n, t, f) for n, t, f in specs_to_run])
        hdr = f"🤖 **Paralel Alt Ajan Raporu ({len(results)} ajan)**"

    is_local_parent = (getattr(ctx, "active_backend", "ollama") or "ollama").strip().lower() == "ollama"
    rep_cap = 1100 if is_local_parent else 6000
    blocks = [hdr]
    for res in results:
        rep_txt = str(res.get("report") or "")
        if len(rep_txt) > rep_cap:
            rep_txt = rep_txt[:rep_cap].rstrip() + "… (kısaltıldı)"
        blocks.append(
            f"\n### `{res['name']}` [`{res['model']}`] ({res['focus']} · {res['steps']} adım · {res['elapsed_s']}s)\n{rep_txt}"
        )
    return "\n".join(blocks)
