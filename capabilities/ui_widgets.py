"""
Blob Assistant — Declarative Rich UI Component Tool (`render_ui_widget`).

Allows any LLM (local or remote) to render interactive tables, SVG charts (bar, horizontal bar,
line, area, pie, donut), KPI metric grids, comparison/diagnostic cards, step checklists,
key-value spec sheets, and callouts simply by filling structured JSON values — ZERO HTML/CSS/SVG
coding required!
"""

from __future__ import annotations

import json
from typing import Any

from capabilities.registry import ToolContext, tool
from core.models import ToolResult

SUPPORTED_WIDGET_TYPES = {
    "table",
    "chart",
    "metrics",
    "cards",
    "steps",
    "kv",
    "callout",
}


def normalize_widget_payload(widget_type: str, title: str, data: dict[str, Any] | list[Any] | None) -> dict[str, Any]:
    wtype = (widget_type or "").strip().lower()
    aliases = {
        "kpi": "metrics",
        "stats": "metrics",
        "metric": "metrics",
        "comparison": "cards",
        "card": "cards",
        "timeline": "steps",
        "checklist": "steps",
        "roadmap": "steps",
        "alert": "callout",
        "banner": "callout",
        "spec": "kv",
        "bar": "chart",
        "line": "chart",
        "pie": "chart",
        "donut": "chart",
        "area": "chart",
    }
    if wtype in ("bar", "line", "pie", "donut", "area"):
        base_data = dict(data) if isinstance(data, dict) else {}
        base_data.setdefault("chart_type", wtype)
        data = base_data
        wtype = "chart"
    else:
        wtype = aliases.get(wtype, wtype)

    if wtype not in SUPPORTED_WIDGET_TYPES:
        raise ValueError(
            f"Unsupported widget_type '{widget_type}'. Use one of: {', '.join(sorted(SUPPORTED_WIDGET_TYPES))}."
        )

    payload: dict[str, Any] = data if isinstance(data, dict) else {"items": list(data or [])}
    return {
        "type": wtype,
        "title": str(title or "").strip(),
        "data": payload,
    }


@tool(
    name="render_ui_widget",
    description=(
        "Sohbette hazır, şık ve etkileşimli bir UI bileşeni (tablo, grafik, KPI metrik kartı, "
        "karşılaştırma kartları, adım/checklist, key-value tablosu veya uyarı kutusu) oluşturur. "
        "HTML/SVG kodu yazma — yalnızca veri değerlerini ver! "
        "Tipler: `table` ({columns, rows}), `chart` ({chart_type:'bar'|'horizontal_bar'|'line'|'area'|'pie'|'donut', labels, series:[{name, values}], unit}), "
        "`metrics` ({items:[{label, value, delta, trend:'up'|'down'|'neutral', sub}]}), "
        "`cards` ({cards:[{title, badge, tone, summary, bullets, footer}]}), "
        "`steps` ({items:[{title, status:'done'|'in_progress'|'pending'|'error', detail}]}), "
        "`kv` ({pairs:[{key, value, badge}]}), `callout` ({tone:'info'|'success'|'warning'|'danger', body})."
    ),
    group="files",
    risk="safe",
    parameters={
        "widget_type": {
            "type": "string",
            "description": "table | chart | metrics | cards | steps | kv | callout",
            "required": True,
        },
        "title": {"type": "string", "description": "Bileşen başlığı", "required": True},
        "data": {
            "type": "object",
            "description": "Bileşenin yapılandırılmış JSON verisi",
            "required": True,
        },
    },
    keywords=["tablo", "grafik", "chart", "kart", "card", "metrik", "kpi", "karşılaştır", "özet", "widget", "rapor"],
)
def render_ui_widget(
    widget_type: str,
    title: str,
    data: dict[str, Any],
    ctx: ToolContext | None = None,
) -> ToolResult:
    try:
        widget = normalize_widget_payload(widget_type, title, data)
    except ValueError as exc:
        return ToolResult.error(f"❌ {exc}")

    # Validate minimal shape so UI always renders cleanly
    wt = widget["type"]
    wd = widget["data"]
    if wt == "table" and not (wd.get("columns") or wd.get("rows")):
        return ToolResult.error("❌ `table` widget için `columns` ve `rows` alanları gerekli.")
    if wt == "chart" and not (wd.get("labels") and wd.get("series")):
        return ToolResult.error("❌ `chart` widget için `labels` ve `series: [{name, values}]` alanları gerekli.")

    summary = f"✅ UI Widget oluşturuldu: `{wt}` — \"{widget['title']}\" (sohbet yanıtına otomatik eklenecek; ham HTML/JSON tekrar yazmana gerek yok)."
    return ToolResult(
        text=summary,
        kind="widget",
        meta={"widget": widget},
    )
