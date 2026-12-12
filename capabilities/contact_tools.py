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
    name="schedule_contact_message",
    description=(
        "Bir kişiye belirli aralıklarla veya belirli bir saatte otomatik mesaj gönderme zamanlayıcısı kurar, listeler, "
        "duraklatır, devam ettirir veya siler. İki modu vardır:\n"
        "- mode='static' (en az 15 sn): Sabit metni birebir yollar (yapay zekâ çalışmaz; örn. 'Selam ne haber', 'Günaydın').\n"
        "- mode='ai' (en az 15 sn): Her tetiklenmede yerel Asistanı ve araçlarını (örn. web_search) çalıştırır, taze "
        "haber/hava durumu/özet gibi güncel içeriği gerçekten araştırıp üreterek doğrudan kişiye yollar (üst üste binmez, "
        "önceki çalışma bitmeden yenisi başlamaz)! "
        "KURAL: Kullanıcı güncel bilgi (haber, hava durumu, fiyat, özet vb.) istediğinde ASLA mode='static' ile sahte/yer tutucu metin gönderme, "
        "ASLA '5 dakika sınırı var' veya 'sistemi yorar' diyerek reddetme; doğrudan mode='ai' ile aracı çağır!\n"
        "Yeni zamanlayıcı kurmak veya devam ettirmek için her zaman kullanıcıdan onay istenir."
    ),
    group="contacts",
    risk="moderate",
    parameters={
        "action": {
            "type": "string",
            "enum": ["create", "list", "pause", "resume", "delete"],
            "description": "create | list | pause | resume | delete",
            "required": True,
        },
        "name": {"type": "string", "description": "Kişi adı veya ID (action=create için gerekli)"},
        "text": {
            "type": "string",
            "description": "mode='static' için birebir gönderilecek sabit mesaj metni; mode='ai' için yapay zekânın her seferinde çalıştıracağı görev talimatı (örn. 'Yeni Zelanda ile ilgili son önemli haberleri web_search ile ara ve kısa bir Türkçe mesaj olarak özetle.')",
        },
        "schedule": {
            "type": "string",
            "description": "Zamanlama: 'every 30s', 'every 5m', 'every 2h', '0 10 * * *' veya 'once 2026-12-24 09:00'",
        },
        "mode": {
            "type": "string",
            "enum": ["static", "ai"],
            "description": "'static' (sabit metin, >=15s) veya 'ai' (her seferinde yapay zekâ + web araması ile yeni içerik üretip gönderir, >=15s). Dinamik/güncel içerik için mutlaka 'ai' seç.",
        },
        "msg_format": {
            "type": "string",
            "enum": ["auto", "news", "weather", "market", "reminder", "summary", "casual"],
            "description": "mode='ai' için mesaj formatı: 'auto' (ajan içeriğe göre otomatik seçer), 'news' (haber bülteni), 'weather' (hava durumu), 'market' (finans/piyasa), 'reminder' (hatırlatma), 'summary' (özet), 'casual' (sohbet).",
        },
        "allow_stop": {
            "type": "boolean",
            "description": "Alıcıya gönderim sıklığını göster ve alıcının DURDUR / STOP / 🛑 tepkisi ile durdurabilmesine izin ver (mode='ai' için varsayılan true, 'static' için varsayılan false).",
        },
        "task_id": {"type": "string", "description": "pause / resume / delete için görev kimliği (action=list gösterir)"},
    },
    keywords=[
        "zamanla", "zamanlayıcı", "zamanlayici", "timer", "her", "saniye", "sn", "dakika", "dk", "saat",
        "tekrar", "döngü", "dongu", "periyodik", "düzenli", "schedule", "every", "repeat", "timed", "mesaj",
    ],
)
async def schedule_contact_message(
    action: str,
    name: str = "",
    text: str = "",
    schedule: str = "",
    mode: str = "static",
    msg_format: str = "auto",
    allow_stop: bool | None = None,
    task_id: str = "",
    ctx: ToolContext | None = None,
) -> str:
    from datetime import datetime
    from core import scheduler as sch

    if not ctx or not ctx.db:
        return "❌ Zamanlayıcı burada kullanılamıyor."
    act = (action or "").strip().lower()
    if act == "list":
        tasks = [t for t in ctx.db.list_scheduled_tasks() if sch.is_contact_task(t)]
        if not tasks:
            return "Kayıtlı zamanlı kişi mesajı yok."
        lines = []
        for t in tasks:
            try:
                when = sch.describe(t["schedule"])
            except sch.ScheduleError:
                when = t["schedule"]
            nxt_s = datetime.fromtimestamp(t["next_run_ts"]).strftime("%Y-%m-%d %H:%M:%S") if t.get("next_run_ts") else "—"
            state = "aktif" if t.get("enabled") else "duraklatıldı"
            mtag = "🤖 AI" if t.get("persona_id") != sch.MESSAGE_RUNNER else "⏰ Sabit"
            lines.append(f"• {t['id']} · [{mtag}] {t['name']} · {when} · {state} · sonraki: {nxt_s} · \"{t['prompt'][:80]}\"")
        return "\n".join(lines)

    if act == "create":
        msg = (text or "").strip()
        if not (name or "").strip() or not msg or not (schedule or "").strip():
            return "⚠️ action=create için `name`, `text` ve `schedule` alanları gerekli."
        contact = ctx.db.find_contact(name)
        if not contact:
            return f"⚠️ '{name}' kayıtlı kişilerde bulunamadı. Önce `list_contacts` ile isimleri kontrol edebilirsin."
        if not contact.get("identities"):
            return f"⚠️ {contact['name']} için bağlı bir mesajlaşma kanalı yok."
        is_ai = (mode or "static").strip().lower() == "ai"
        min_sec = sch.MIN_AI_CONTACT_INTERVAL_SEC if is_ai else sch.MIN_MSG_INTERVAL_SEC
        try:
            s = sch.validate(schedule, min_seconds=min_sec)
            nxt = sch.next_run(s, min_seconds=min_sec)
        except sch.ScheduleError as exc:
            return f"⚠️ Geçersiz zamanlama: {exc}"
        if not nxt:
            return "⚠️ Belirtilen zaman geçmişte kalıyor."
        runner = "ass" if is_ai else sch.MESSAGE_RUNNER
        prefix = "🤖" if is_ai else "✉️"
        fmt_val = sch.normalize_msg_format(msg_format)
        stop_val = is_ai if allow_stop is None else bool(allow_stop)
        t = ctx.db.add_scheduled_task(
            name=f"{prefix} {contact['name']}"[:120],
            prompt=msg[:4000],
            persona_id=runner,
            schedule=s,
            deliver=f"contacts:{contact['id']}",
            next_run_ts=nxt,
            msg_format=fmt_val,
            allow_stop=stop_val,
        )
        if ctx.bus:
            await ctx.bus.publish("schedule_updated", {"id": t["id"]})
        nxt_s = datetime.fromtimestamp(nxt).strftime("%Y-%m-%d %H:%M:%S")
        mode_desc = "🤖 Yapay Zekâ (her seferinde yeni içerik üretir)" if is_ai else "⏰ Sabit metin"
        return (
            f"✅ Zamanlı mesaj kuruldu ({t['id']}): {contact['name']} → {sch.describe(s)} [{mode_desc}] "
            f"(ilk gönderim: {nxt_s}). İçerik/talimat: \"{msg[:160]}\". "
            "Kişi ekranından, sol kenar çubuğundaki Actions bölümünden veya buradan durdurup düzenleyebilirsin."
        )

    if act in ("pause", "resume", "delete"):
        t = ctx.db.get_scheduled_task(task_id) if task_id else None
        if not t or not sch.is_contact_task(t):
            return "⚠️ Geçerli bir zamanlı mesaj `task_id` ver (önce action=list ile görebilirsin)."
        if act == "delete":
            ctx.db.delete_scheduled_task(task_id)
            if ctx.bus:
                await ctx.bus.publish("schedule_updated", {"id": task_id})
            return f"🗑️ Zamanlı mesaj silindi: {t['name']} ({task_id})."
        if act == "pause":
            ctx.db.update_scheduled_task(task_id, enabled=False)
            if ctx.bus:
                await ctx.bus.publish("schedule_updated", {"id": task_id})
            return f"⏸️ Zamanlı mesaj duraklatıldı: {t['name']} ({task_id})."
        try:
            nxt = sch.next_run(t["schedule"], min_seconds=sch.min_seconds_for_task(t))
        except sch.ScheduleError as exc:
            return f"⚠️ Geçersiz zamanlama: {exc}"
        if not nxt:
            return "⚠️ Bu tek seferlik zamanlı mesajın süresi geçmiş; yeni bir tane oluştur."
        ctx.db.update_scheduled_task(task_id, enabled=True, next_run_ts=nxt)
        if ctx.bus:
            await ctx.bus.publish("schedule_updated", {"id": task_id})
        nxt_s = datetime.fromtimestamp(nxt).strftime("%Y-%m-%d %H:%M:%S")
        return f"▶️ Zamanlı mesaj devam ettirildi: {t['name']} (sonraki: {nxt_s})."

    return "⚠️ action şu değerlerden biri olmalı: create, list, pause, resume, delete."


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
