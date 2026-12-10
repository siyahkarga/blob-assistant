"""
Blob Assistant — Contact Management, Cross-Channel Messaging & Memory Tools.
Allows natural language control ("Kaya ile konuşmayı 2 saatliğine aç", "Ahmet'e mesaj at",
"Kaya hakkında ne biliyoruz?").
"""

from __future__ import annotations

import json
import time

from capabilities.registry import ToolContext, tool
from core.models import OutboundMessage


@tool(
    name="list_contacts",
    description="Signal, WhatsApp ve Telegram'daki tüm kayıtlı kişileri, otomatik cevap durumlarını (off/draft/auto) ve kanallarını listeler.",
    group="contacts",
    parameters={},
    keywords=["kişiler", "liste", "kimler", "aktif", "signal", "whatsapp", "telegram"],
)
def list_contacts(ctx: ToolContext) -> str:
    contacts = ctx.db.list_contacts(include_admin=False)
    if not contacts:
        return "Henüz kayıtlı kişi yok."
    icons = {"off": "🚫 Kapalı", "draft": "📝 Taslak", "auto": "✅ Otomatik"}
    lines = ["👥 Kayıtlı Kişiler:"]
    for c in contacts:
        chans = ", ".join(sorted({i["channel"] for i in c.get("identities", [])})) or "-"
        extra = ""
        if c.get("reply_until"):
            mins = max(1, int((c["reply_until"] - time.time()) / 60))
            extra = f" ({mins} dk kaldı)"
        lines.append(
            f"• {c['name']} — {icons.get(c['reply_mode'], c['reply_mode'])}{extra} | Kanallar: {chans} | {c['message_count']} mesaj"
        )
    return "\n".join(lines)


@tool(
    name="set_contact_reply_mode",
    description="Belirli bir kişi için asistanın cevap verme modunu değiştirir: 'off' (kapalı), 'draft' (taslak onaylı), 'auto' (tam otomatik). İsteğe bağlı süre (dakika) verilebilir.",
    group="contacts",
    parameters={
        "name": {"type": "string", "description": "Kişinin adı veya telefon/ID bilgisi", "required": True},
        "mode": {"type": "string", "enum": ["off", "draft", "auto"], "description": "Yeni mod", "required": True},
        "duration_minutes": {"type": "integer", "description": "Opsiyonel süre (dakika). Boşsa süresiz."},
    },
    keywords=["aktif", "deaktif", "aç", "kapat", "konuş", "cevap", "taslak", "otomatik"],
)
async def set_contact_reply_mode(
    name: str, mode: str, duration_minutes: int | None = None, ctx: ToolContext | None = None
) -> str:
    if not ctx:
        return "❌ Context yok."
    updated = ctx.db.set_contact_reply_mode(name, mode, duration_minutes=duration_minutes)
    if not updated:
        return f"⚠️ '{name}' adında kayıtlı kişi bulunamadı. Önce `list_contacts` ile isimleri kontrol edebilirsin."
    if ctx.bus:
        await ctx.bus.publish("contact_updated", updated)
    labels = {"off": "KAPALI 🚫", "draft": "TASLAK ONAYLI 📝", "auto": "TAM OTOMATİK ✅"}
    dur = f" ({duration_minutes} dk)" if duration_minutes and mode != "off" else ""
    return f"{updated['name']} için mod → {labels.get(mode, mode)}{dur}"


@tool(
    name="get_contact_profile",
    description="Bir kişinin öğrenilmiş profilini, ilişki özetini, üslubunu ve son konuşmalarını getirir.",
    group="contacts",
    parameters={"name": {"type": "string", "description": "Kişi adı veya ID", "required": True}},
    keywords=["profil", "kimdir", "hakkında", "konuştuk", "ilişki"],
)
def get_contact_profile(name: str, ctx: ToolContext) -> str:
    contact = ctx.db.find_contact(name)
    if not contact:
        return f"⚠️ '{name}' bulunamadı."
    scope = ctx.db.contact_scope(contact["id"])
    facts = ctx.db.list_facts(scope, limit=15)
    recent = ctx.db.get_recent_messages(scope, limit=10)
    out = [
        f"👤 {contact['name']} (Mod: {contact['reply_mode']}, Dil: {contact.get('lang') or '?'})",
        f"Kanallar: {json.dumps(contact.get('identities', []), ensure_ascii=False)}",
    ]
    if contact.get("profile"):
        out.append("📋 Profil: " + json.dumps(contact["profile"], ensure_ascii=False))
    if contact.get("owner_style"):
        out.append("🗣️ Senin bu kişiyle üslubun: " + json.dumps(contact["owner_style"], ensure_ascii=False))
    if facts:
        out.append("🧠 Bilinenler:\n" + "\n".join(f"  - [{f['category']}] {f['content']}" for f in facts))
    if recent:
        out.append(
            "💬 Son Mesajlar:\n"
            + "\n".join(f"  [{m['channel']}] {m['sender_role']}: {m['content'][:160]}" for m in recent)
        )
    return "\n\n".join(out)


@tool(
    name="send_message_to_contact",
    description="Belirli bir kişiye Signal, WhatsApp veya Telegram üzerinden mesaj gönderir (veya kanal belirtilmezse ilk aktif kanalından yollar).",
    group="contacts",
    risk="moderate",
    parameters={
        "name": {"type": "string", "description": "Kişi adı veya ID", "required": True},
        "text": {"type": "string", "description": "Gönderilecek mesaj metni", "required": True},
        "channel": {"type": "string", "description": "Opsiyonel kanal: signal | whatsapp | telegram"},
    },
    keywords=["mesaj", "gönder", "yaz", "cevap", "signal", "whatsapp", "telegram"],
)
async def send_message_to_contact(
    name: str, text: str, channel: str = "", ctx: ToolContext | None = None
) -> str:
    if not ctx or not ctx.channel_manager:
        return "❌ Kanal yöneticisi bağlı değil."
    contact = ctx.db.find_contact(name)
    if not contact:
        return f"⚠️ '{name}' kayıtlı kişilerde bulunamadı."
    idents = contact.get("identities", [])
    chosen = None
    if channel:
        chosen = next((i for i in idents if i["channel"] == channel.lower()), None)
    if not chosen and idents:
        chosen = idents[0]
    if not chosen:
        return f"⚠️ {contact['name']} için bağlı bir mesajlaşma kanalı yok."

    ok = await ctx.channel_manager.send_outbound(
        OutboundMessage(
            channel=chosen["channel"],
            target_external_id=chosen["external_id"],
            text=text,
        ),
        contact_id=contact["id"],
        sender_role="agent",
    )
    if ok:
        return f"✅ {contact['name']} ({chosen['channel']}) kişisine gönderildi."
    return f"❌ {chosen['channel']} kanalı aktif değil veya gönderim başarısız."


@tool(
    name="search_memory",
    description="Mevcut izole oturumun (veya izinliyse bir kişinin) geçmiş mesajlarında ve öğrenilmiş olgularında arama yapar.",
    group="memory",
    parameters={
        "query": {"type": "string", "description": "Aranacak konu veya ifade", "required": True},
        "contact_name": {"type": "string", "description": "Opsiyonel: belirli bir kişinin konuşmasında ara (yalnızca yetkili kişiliklerde)"},
    },
    keywords=["hatırla", "geçmiş", "hafıza", "aramak", "ne demişti"],
)
async def search_memory(query: str, contact_name: str = "", ctx: ToolContext | None = None) -> str:
    if not ctx:
        return ""
    target_scope = ctx.scope
    if contact_name and ctx.persona_id == "ass":
        c = ctx.db.find_contact(contact_name)
        if c:
            target_scope = ctx.db.contact_scope(c["id"])

    emb = None
    try:
        emb = await ctx.llm_factory.get("ollama").embed(query)
    except Exception:
        pass

    facts = ctx.db.search_facts(target_scope, query, query_embedding=emb, top_k=5)
    msgs = ctx.db.search_messages(target_scope, query, query_embedding=emb, top_k=6)
    lines = []
    if facts:
        lines.append("🧠 Olgular:")
        for f in facts:
            lines.append(f"  • [{f['category']}] {f['content']}")
    if msgs:
        lines.append("💬 İlgili Mesajlar:")
        for m in msgs:
            lines.append(f"  • ({m['created_at'][:10]}) {m['sender_role']}: {m['content'][:220]}")
    return "\n".join(lines) if lines else "İlgili kayıt bulunamadı."


@tool(
    name="save_memory_fact",
    description="Önemli bir bilgiyi, tercihi veya notu mevcut izole hafızaya kalıcı olarak kaydeder.",
    group="memory",
    parameters={
        "content": {"type": "string", "description": "Kaydedilecek net bilgi", "required": True},
        "category": {"type": "string", "description": "Kategori: preference | project | note | reminder | bio"},
        "pinned": {"type": "boolean", "description": "True ise her zaman yüksek öncelikle hatırlanır"},
    },
    keywords=["kaydet", "unutma", "not al", "hatırla"],
)
def save_memory_fact(
    content: str, category: str = "note", pinned: bool = False, ctx: ToolContext | None = None
) -> str:
    if not ctx:
        return "❌ Context yok."
    fact = ctx.db.add_fact(scope=ctx.scope, content=content, category=category, pinned=pinned)
    return f"✅ Hafızaya kaydedildi [{fact['category']}]: {fact['content']}"
