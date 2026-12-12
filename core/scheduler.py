"""
Blob Assistant — scheduled tasks.

A scheduled task is a prompt that runs by itself at set times, in its own chat ("⏰ <name>"), with the Agent or the
Assistant. The answer stays in that chat and can also be sent to you on Telegram, Signal or WhatsApp.

Schedules (local time):
  * cron, 5 fields:        "0 9 * * 1-5"   (minute hour day-of-month month day-of-week; 0/7 = Sunday)
  * every N minutes/hours: "every 30m", "every 2h", "every 1d"
  * once:                  "once 2026-12-24 09:00"

Runs happen without anyone watching, so nothing is approved on your behalf: an action that needs approval waits for
you in the app (and is refused when it times out); the run's report says what was held.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any

log = logging.getLogger("my_assistant.scheduler")

_DOW_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
_MON_NAMES = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_EVERY_RE = re.compile(r"^every\s+(\d+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hours?|d|days?)$", re.I)
_ONCE_RE = re.compile(r"^once\s+(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$", re.I)
MIN_INTERVAL_MIN = 5
MIN_MSG_INTERVAL_SEC = 15
MIN_AI_CONTACT_INTERVAL_SEC = 15
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_UNIT_NAMES = {"s": "second", "m": "minute", "h": "hour", "d": "day"}


class ScheduleError(ValueError):
    pass


def _field(spec: str, lo: int, hi: int, names: dict[str, int] | None = None) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip().lower()
        if not part:
            raise ScheduleError(f"empty field in {spec!r}")
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            if not st.isdigit() or int(st) < 1:
                raise ScheduleError(f"bad step in {spec!r}")
            step = int(st)
        if names:
            for k, v in names.items():
                part = part.replace(k, str(v))
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            if not (x.isdigit() and y.isdigit()):
                raise ScheduleError(f"bad range in {spec!r}")
            a, b = int(x), int(y)
        elif part.isdigit():
            a = b = int(part)
            if step > 1:
                b = hi
        else:
            raise ScheduleError(f"bad value {part!r} in {spec!r}")
        if a < lo or b > hi or a > b:
            raise ScheduleError(f"{spec!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


class Cron:
    def __init__(self, expr: str) -> None:
        parts = expr.split()
        if len(parts) != 5:
            raise ScheduleError("a cron schedule has 5 fields: minute hour day-of-month month day-of-week")
        self.minutes = _field(parts[0], 0, 59)
        self.hours = _field(parts[1], 0, 23)
        self.dom = _field(parts[2], 1, 31)
        self.months = _field(parts[3], 1, 12, _MON_NAMES)
        dow = _field(parts[4], 0, 7, _DOW_NAMES)
        self.dow = {0 if d == 7 else d for d in dow}
        self.dom_any = parts[2].strip() == "*"
        self.dow_any = parts[4].strip() == "*"

    def _day_ok(self, d: datetime) -> bool:
        if d.month not in self.months:
            return False
        cron_dow = (d.weekday() + 1) % 7  # Python Monday=0 → cron Monday=1, Sunday=0
        if self.dom_any and self.dow_any:
            return True
        if self.dom_any:
            return cron_dow in self.dow
        if self.dow_any:
            return d.day in self.dom
        return d.day in self.dom or cron_dow in self.dow  # classic cron: either matches

    def next_after(self, after: datetime) -> datetime:
        t = (after + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for _ in range(366 * 2):
            if self._day_ok(t):
                for h in sorted(self.hours):
                    if h < t.hour:
                        continue
                    for m in sorted(self.minutes):
                        if h == t.hour and m < t.minute:
                            continue
                        return t.replace(hour=h, minute=m)
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
        raise ScheduleError("this schedule never runs")


def validate(schedule: str, *, min_seconds: int = MIN_INTERVAL_MIN * 60) -> str:
    s = " ".join((schedule or "").split())
    if not s:
        raise ScheduleError("schedule is empty")
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        seconds = n * _UNIT_SECONDS[unit]
        if seconds < min_seconds:
            if min_seconds < 60:
                raise ScheduleError(f"the shortest interval is {min_seconds} seconds")
            raise ScheduleError(f"the shortest interval is {min_seconds // 60} minutes")
        return f"every {n}{unit}"
    if _ONCE_RE.match(s):
        return s.lower()
    Cron(s)
    return s


def next_run(schedule: str, after_ts: float | None = None, *, min_seconds: int = MIN_INTERVAL_MIN * 60) -> float:
    """Next run time (epoch seconds) strictly after `after_ts`; 0 when a one-shot schedule is over."""
    after = datetime.fromtimestamp(after_ts if after_ts is not None else time.time())
    s = validate(schedule, min_seconds=min_seconds)
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        return (after + timedelta(seconds=n * _UNIT_SECONDS[unit])).timestamp()
    m = _ONCE_RE.match(s)
    if m:
        when = datetime.strptime(f"{m.group(1)} {int(m.group(2)):02d}:{m.group(3)}", "%Y-%m-%d %H:%M")
        return when.timestamp() if when > after else 0.0
    return Cron(s).next_after(after).timestamp()


def describe(schedule: str, *, min_seconds: int = MIN_MSG_INTERVAL_SEC) -> str:
    s = validate(schedule, min_seconds=min_seconds)
    m = _EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0].lower()
        return f"every {n} {_UNIT_NAMES[unit]}{'s' if n != 1 else ''}"
    if _ONCE_RE.match(s):
        return s.replace("once ", "once on ")
    parts = s.split()
    if parts[0].isdigit() and parts[1].isdigit() and parts[2] == "*" and parts[3] == "*":
        hhmm = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
        if parts[4] == "*":
            return f"every day at {hhmm}"
        if parts[4] == "1-5":
            return f"weekdays at {hhmm}"
        names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
        if parts[4].isdigit():
            return f"every {names[int(parts[4]) % 7]} at {hhmm}"
    return f"cron {s}"


CHANNELS = ("telegram", "signal", "whatsapp")
MESSAGE_RUNNER = "msg"  # a scheduled message: no model, the text goes out as written
MESSAGE_FORMATS = ("auto", "news", "weather", "market", "reminder", "summary", "casual")
STOP_TASK_TOKEN = "[[STOP_TASK]]"
STOP_REACTION_EMOJIS = frozenset({"🛑", "✋", "🚫", "❌", "✖", "⏹"})

_LANG_NAMES = {
    "tr": "Turkish",
    "en": "English",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "ja": "Japanese",
    "zh": "Chinese",
}

_IT_WORDS_RE = re.compile(r"\b(ciao|grazie|notizie|meteo|ferma|oggi|domani|messaggio|buongiorno|buonasera)\b", re.I)
_PT_WORDS_RE = re.compile(r"\b(olá|obrigado|obrigada|notícias|parar|amanhã|hoje|bom\s+dia|boa\s+noite|você)\b", re.I)
_EXPLICIT_LANG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("en", re.compile(r"\b(?:in\s+english|speak\s+english|ingilizce(?:\s+olarak|\s+yaz|\s+gönder|\s+gonder|\s+yolla|\s+özetle|\s+ozetle)?)\b", re.I)),
    ("tr", re.compile(r"\b(?:in\s+turkish|türkçe(?:\s+olarak|\s+yaz|\s+gönder|\s+yolla|\s+özetle)?|turkce(?:\s+olarak|\s+yaz|\s+gonder|\s+yolla|\s+ozetle)?)\b", re.I)),
    ("de", re.compile(r"\b(?:in\s+german|auf\s+deutsch|almanca)\b", re.I)),
    ("es", re.compile(r"\b(?:in\s+spanish|en\s+español|en\s+espanol|ispanyolca)\b", re.I)),
    ("fr", re.compile(r"\b(?:in\s+french|en\s+français|en\s+francais|fransızca|fransizca)\b", re.I)),
    ("it", re.compile(r"\b(?:in\s+italian|in\s+italiano|italyanca)\b", re.I)),
    ("pt", re.compile(r"\b(?:in\s+portuguese|em\s+português|em\s+portugues|portekizce)\b", re.I)),
    ("ru", re.compile(r"\b(?:in\s+russian|по-русски|rusça|rusca)\b", re.I)),
    ("ja", re.compile(r"\b(?:in\s+japanese|日本語で|japonca)\b", re.I)),
    ("zh", re.compile(r"\b(?:in\s+chinese|用中文|çince|cince)\b", re.I)),
)

_STOP_EXACT = frozenset({
    "stop", "unsubscribe", "cancel", "optout", "opt out", "mute", "quiet", "enough", "end",
    "durdur", "iptal", "dur", "sus", "yeter", "kes", "kapat", "birak", "bitir", "istemiyorum",
    "stopp", "ende", "abmelden",
    "parar", "detener", "basta", "cancelar",
    "arreter", "stoppe", "stopper", "tais toi",
    "ferma", "basta cosi", "annulla",
    "chega", "pare",
    "стоп", "хватит", "отмена", "отписаться",
    "停止", "ストップ", "やめて", "止めて", "取消", "退订",
})

_STOP_PHRASE_RE = re.compile(
    r"(?:"
    r"\b(?:sus|dur|yeter|kes|birak)\s+(?:artik|lutfen|be|ya|abi|kanka|yeter|bu|mesaj)\b"
    r"|\bkonusmayi\s+kes\b"
    r"|\b(?:mesaj|haber|bildirim|bunlari)\s*(?:atma|gonderme|yollama|istemiyorum|kes|durdur|kapat)\b"
    r"|\b(?:artik|bir\s+daha|bana)\s*(?:yazma|mesaj\s+atma|gonderme|yollama|konusma)\b"
    r"|\byazma\s+(?:artik|lutfen|bana)\b"
    r"|\brahatsiz\s+etme\b"
    r"|\bgondermeyi\s+(?:durdur|kes|birak)\b"
    r"|\botomatik\s+mesaj\w*\s*(?:durdur|kapat|iptal|kes)\b"
    r"|\babonelik\w*\s*(?:iptal|durdur|cik)\b"
    r"|\b(?:hayir|yok)\s*,?\s*(?:konusmayi\s+kes|durdur|yazma|gonderme|istemiyorum|sus|yeter)\b"
    r"|\bshut\s+up\b"
    r"|\bstop\s+(?:texting|messaging|sending|chatting|talking|this|it|now|please|updates?|news)\b"
    r"|\b(?:don'?t|do\s+not)\s+(?:text|message|send|write|talk|bother)\b"
    r"|\bleave\s+me\s+alone\b"
    r"|\bno\s+more\s*(?:messages?|news|updates?|texts?)?\b"
    r"|\bopt\s*-?\s*out\b"
    r"|\bbe\s+quiet\b"
    r"|\bplease\s+stop\b"
    r"|\bturn\s+(?:this|it)\s+off\b"
    r"|\b(?:hor|hör)\s+auf\b|\bnicht\s+mehr\s+schreiben\b"
    r"|\bdeja\s+de\s+(?:escribir|enviar)\b|\bno\s+(?:escribas|envies)\b"
    r"|\barrete\s+d'ecrire\b|\bne\s+m'ecris\s+plus\b"
    r"|\bsmetti\s+di\s+scrivere\b|\bnon\s+scrivermi\b"
    r"|\bpare\s+de\s+(?:enviar|escrever)\b"
    r"|перестань\s+писать|не\s+пиши|замолчи|останови"
    r"|送らないで|もういい|やめて|止めて|别发了|不要发|停止发送"
    r")",
    re.I,
)


def normalize_msg_format(fmt: str | None) -> str:
    f = (fmt or "auto").strip().lower()
    return f if f in MESSAGE_FORMATS else "auto"


def is_repeating(schedule: str) -> bool:
    return not bool(_ONCE_RE.match((schedule or "").strip()))


def _norm_lang_code(code: str | None) -> str:
    c = (code or "").strip().lower().split("-")[0][:2]
    return c if c in _LANG_NAMES else ""


def explicit_lang_request(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    for code, pat in _EXPLICIT_LANG_PATTERNS:
        if pat.search(s):
            return code
    return ""


def detect_message_lang(text: str, fallback: str = "en") -> str:
    """Detect language reliably via voice.language.detect_language (never trips on English 'her' etc.)."""
    from voice.language import detect_language as _vdetect

    fb = _norm_lang_code(fallback) if fallback else ""
    s = (text or "").strip()
    if not s:
        return fb
    code = _norm_lang_code(_vdetect(s, fallback="und"))
    if code:
        return code
    if _PT_WORDS_RE.search(s):
        return "pt"
    if _IT_WORDS_RE.search(s):
        return "it"
    return fb


def resolve_recipient_lang(
    db: Any,
    contact: dict[str, Any] | None,
    *,
    sent_text: str = "",
    prompt_text: str = "",
    ui_lang: str = "en",
) -> str:
    """Resolve the best language for a recipient:
    1. Recipient's own incoming messages in chat history (what language they actually speak!)
    2. Contact's stored `lang` (when previously detected from them)
    3. The actual message text being sent (or prompt text)
    4. The user's active UI language (`ui_lang`, default 'en')
    """
    ui_fb = _norm_lang_code(ui_lang) or "en"
    if db and contact and contact.get("id"):
        recent = db.get_recent_messages(db.contact_scope(contact["id"]), limit=20)
        their_texts = [
            (m.get("content") or "").strip()
            for m in recent
            if m.get("sender_role") == "contact" and (m.get("content") or "").strip() not in ("", "(medya)", "(media)")
        ]
        if their_texts:
            sample = "\n".join(their_texts[-8:])[:800]
            heard = detect_message_lang(sample, fallback="")
            if heard:
                return heard
    stored = _norm_lang_code((contact or {}).get("lang"))
    if stored:
        return stored
    if sent_text:
        d = detect_message_lang(sent_text, fallback="")
        if d:
            return d
    if prompt_text:
        d = detect_message_lang(prompt_text, fallback="")
        if d:
            return d
    return ui_fb


def _norm_stop_text(text: str) -> str:
    # Normalize Turkish dotted/dotless I and strip diacritics/punctuation so both ASCII and Unicode variants match
    s = (text or "").strip()
    trans = str.maketrans({
        "İ": "i", "I": "i", "ı": "i", "Ğ": "g", "ğ": "g", "Ü": "u", "ü": "u",
        "Ş": "s", "ş": "s", "Ö": "o", "ö": "o", "Ç": "c", "ç": "c",
        "é": "e", "è": "e", "ê": "e", "à": "a", "á": "a", "í": "i", "ó": "o", "ú": "u", "ñ": "n", "ä": "a", "ß": "ss",
    })
    s = s.translate(trans).lower()
    s = re.sub(r"[^\w\s']", " ", s)
    return " ".join(s.split())


def is_recipient_stop_text(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or len(raw) > 85:
        return False
    norm = _norm_stop_text(raw)
    if not norm:
        return False
    if norm in _STOP_EXACT:
        return True
    return bool(_STOP_PHRASE_RE.search(norm))


def is_stop_reaction(emoji: str) -> bool:
    e = (emoji or "").replace("\ufe0f", "").strip()
    return e in STOP_REACTION_EMOJIS


def describe_localized(schedule: str, lang: str = "en", *, min_seconds: int = MIN_MSG_INTERVAL_SEC) -> str:
    lg = (lang or "en").strip().lower()[:2]
    if lg not in _LANG_NAMES:
        lg = "en"
    if lg == "en":
        d = describe(schedule, min_seconds=min_seconds)
        return d[:1].upper() + d[1:] if d else d
    try:
        s = validate(schedule, min_seconds=min_seconds)
    except ScheduleError:
        return schedule
    m = _EVERY_RE.match(s)
    if m:
        n, u = int(m.group(1)), m.group(2)[0].lower()
        every_tpl = {
            "tr": {"s": f"Her {n} saniyede bir", "m": f"Her {n} dakikada bir", "h": f"Her {n} saatte bir", "d": f"Her {n} günde bir"},
            "de": {"s": f"Alle {n} Sekunden", "m": f"Alle {n} Minuten", "h": f"Alle {n} Stunden", "d": f"Alle {n} Tage"},
            "es": {"s": f"Cada {n} segundos", "m": f"Cada {n} minutos", "h": f"Cada {n} horas", "d": f"Cada {n} días"},
            "fr": {"s": f"Toutes les {n} s", "m": f"Toutes les {n} min", "h": f"Toutes les {n} h", "d": f"Tous les {n} jours"},
            "it": {"s": f"Ogni {n} secondi", "m": f"Ogni {n} minuti", "h": f"Ogni {n} ore", "d": f"Ogni {n} giorni"},
            "pt": {"s": f"A cada {n} segundos", "m": f"A cada {n} minutos", "h": f"A cada {n} horas", "d": f"A cada {n} dias"},
            "ru": {"s": f"Каждые {n} сек.", "m": f"Каждые {n} мин.", "h": f"Каждые {n} ч.", "d": f"Каждые {n} дн."},
            "ja": {"s": f"{n}秒ごと", "m": f"{n}分ごと", "h": f"{n}時間ごと", "d": f"{n}日ごと"},
            "zh": {"s": f"每 {n} 秒", "m": f"每 {n} 分钟", "h": f"每 {n} 小时", "d": f"每 {n} 天"},
        }
        return every_tpl.get(lg, {}).get(u, describe(s, min_seconds=min_seconds))
    parts = s.split()
    if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit() and parts[2] == "*" and parts[3] == "*":
        hhmm = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
        if parts[4] == "*":
            daily = {
                "tr": f"Her gün {hhmm}", "de": f"Täglich um {hhmm}", "es": f"Cada día a las {hhmm}",
                "fr": f"Chaque jour à {hhmm}", "it": f"Ogni giorno alle {hhmm}", "pt": f"Todo dia às {hhmm}",
                "ru": f"Ежедневно в {hhmm}", "ja": f"毎日 {hhmm}", "zh": f"每天 {hhmm}",
            }
            return daily.get(lg, f"Every day at {hhmm}")
        if parts[4] == "1-5":
            wd = {
                "tr": f"Hafta içi {hhmm}", "de": f"Werktags um {hhmm}", "es": f"Entre semana a las {hhmm}",
                "fr": f"En semaine à {hhmm}", "it": f"Giorni feriali alle {hhmm}", "pt": f"Dias úteis às {hhmm}",
                "ru": f"По будням в {hhmm}", "ja": f"平日 {hhmm}", "zh": f"工作日 {hhmm}",
            }
            return wd.get(lg, f"Weekdays at {hhmm}")
        if parts[4].isdigit():
            days_tr = ["Pazar", "Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi"]
            if lg == "tr":
                return f"Her {days_tr[int(parts[4]) % 7]} {hhmm}"
    d = describe(s, min_seconds=min_seconds)
    return d[:1].upper() + d[1:] if d else d


def stop_button_label(lang: str = "en") -> str:
    labels = {
        "tr": "⏹ Durdur", "en": "⏹ Stop", "de": "⏹ Stoppen", "es": "⏹ Detener",
        "fr": "⏹ Arrêter", "it": "⏹ Ferma", "pt": "⏹ Parar", "ru": "⏹ Стоп",
        "ja": "⏹ 停止", "zh": "⏹ 停止",
    }
    return labels.get((lang or "en").lower()[:2], "⏹ Stop")


def contact_stop_footer(schedule: str, lang: str = "en", channel: str = "signal") -> str:
    lg = (lang or "en").strip().lower()[:2]
    if lg not in _LANG_NAMES:
        lg = "en"
    cadence = describe_localized(schedule, lg)
    if channel == "telegram":
        tpl = {
            "tr": f'⏱️ {cadence} · Durdurmak için aşağıdaki butona basın veya "DURDUR" yazın',
            "en": f"⏱️ {cadence} · Tap Stop below or reply STOP",
            "de": f"⏱️ {cadence} · Unten auf Stoppen tippen oder STOPP antworten",
            "es": f"⏱️ {cadence} · Pulsa Detener abajo o responde STOP",
            "fr": f"⏱️ {cadence} · Appuyez sur Arrêter ou répondez STOP",
            "it": f"⏱️ {cadence} · Tocca Ferma qui sotto o rispondi STOP",
            "pt": f"⏱️ {cadence} · Toque em Parar abaixo ou responda PARAR",
            "ru": f"⏱️ {cadence} · Нажмите «Стоп» ниже или ответьте СТОП",
            "ja": f"⏱️ {cadence} · 下の「停止」を押すか「停止」と返信してください",
            "zh": f"⏱️ {cadence} · 点击下方停止或回复「停止」",
        }
    else:
        tpl = {
            "tr": f'⏱️ {cadence} · Durdurmak için "DURDUR" yazın veya 🛑 ile tepki verin',
            "en": f"⏱️ {cadence} · Reply STOP or react 🛑 to stop",
            "de": f"⏱️ {cadence} · Zum Beenden STOPP antworten oder mit 🛑 reagieren",
            "es": f"⏱️ {cadence} · Responde STOP o reacciona con 🛑 para detener",
            "fr": f"⏱️ {cadence} · Répondez STOP ou réagissez avec 🛑 pour arrêter",
            "it": f"⏱️ {cadence} · Rispondi STOP o reagisci con 🛑 per fermare",
            "pt": f"⏱️ {cadence} · Responda PARAR ou reaja com 🛑 para parar",
            "ru": f"⏱️ {cadence} · Ответьте СТОП или поставьте 🛑, чтобы остановить",
            "ja": f"⏱️ {cadence} · 停止するには「停止」と返信するか 🛑 でリアクション",
            "zh": f"⏱️ {cadence} · 回复「停止」或用 🛑 表情回应即可停止",
        }
    return f"\n\n───\n{tpl.get(lg, tpl['en'])}"


def stop_confirmation_text(lang: str = "en", task_names: list[str] | None = None) -> str:
    lg = (lang or "en").strip().lower()[:2]
    tpl = {
        "tr": "⏹️ Tamam, zamanlı mesaj gönderimi durduruldu.",
        "en": "⏹️ Done — scheduled messages have been stopped.",
        "de": "⏹️ Alles klar — geplante Nachrichten wurden gestoppt.",
        "es": "⏹️ Listo — los mensajes programados se han detenido.",
        "fr": "⏹️ C'est noté — les messages programmés ont été arrêtés.",
        "it": "⏹️ Fatto — i messaggi programmati sono stati fermati.",
        "pt": "⏹️ Pronto — as mensagens agendadas foram interrompidas.",
        "ru": "⏹️ Готово — запланированные сообщения остановлены.",
        "ja": "⏹️ 了解しました。定期メッセージの送信を停止しました。",
        "zh": "⏹️ 好的，定时消息已停止发送。",
    }
    return tpl.get(lg, tpl["en"])


def format_prompt_rules(msg_format: str) -> str:
    fmt = normalize_msg_format(msg_format)
    if fmt == "news":
        return (
            "FORMAT (News / Briefing):\n"
            "Start with a crisp emoji headline (`📰 <Topic> · <Time/Date>`), leave a blank line, then list 2–4 scannable "
            "bullet points (`• <Short Topic>: <1–2 crisp factual sentences> (<Source>)`). Avoid dense walls of text."
        )
    if fmt == "weather":
        return (
            "FORMAT (Weather):\n"
            "Start with `🌤️ <Location> — <Condition>`, then 2–4 short `•` bullet lines covering temperature/range, "
            "wind/precipitation, and any weather alerts."
        )
    if fmt == "market":
        return (
            "FORMAT (Finance / Market):\n"
            "Start with `📈 <Asset or Market>`, then 2–4 crisp `•` bullet lines with current price/level, change (▲/▼ %), "
            "and the key driver."
        )
    if fmt == "reminder":
        return (
            "FORMAT (Reminder):\n"
            "Start with `🔔 <Clear Action / Reminder>`, followed by at most 1–2 short helpful lines."
        )
    if fmt == "summary":
        return (
            "FORMAT (Digest / Summary):\n"
            "Start with `📋 <Topic>`, leave a blank line, then 2–4 concise `•` bullet highlights."
        )
    if fmt == "casual":
        return (
            "FORMAT (Friendly / Casual Chat):\n"
            "Write a short, warm, natural 1–3 sentence message like a real person texting — no stiff headers or bullet lists."
        )
    return (
        "FORMAT (Auto-select the best structured layout for the instruction):\n"
        "- News / updates -> `📰 <Short Headline>` + blank line + 2–4 crisp `•` bullets with source names (never a dense paragraph)\n"
        "- Weather -> `🌤️ <Location> — <Condition>` + short temperature/rain/alert `•` lines\n"
        "- Finance / crypto / prices -> `📈 <Asset>` + price, ▲/▼ % change, and brief driver\n"
        "- Reminder / task -> `🔔 <Clear short reminder>`\n"
        "- Digest / research / tips -> `📋 <Topic>` + concise `•` bullets\n"
        "- Friendly chat / check-in -> warm natural 1–3 sentences without stiff headers"
    )


def message_targets(task: dict[str, Any]) -> list[str]:
    d = str(task.get("deliver") or "")
    return [x for x in d.split(":", 1)[1].split(",") if x] if d.startswith("contacts:") else []


def is_contact_task(task: dict[str, Any]) -> bool:
    return bool(message_targets(task))


def min_seconds_for_task(task: dict[str, Any]) -> int:
    if task.get("persona_id") == MESSAGE_RUNNER:
        return MIN_MSG_INTERVAL_SEC
    if is_contact_task(task):
        return MIN_AI_CONTACT_INTERVAL_SEC
    return MIN_INTERVAL_MIN * 60


class Scheduler:
    """Runs due scheduled tasks inside the daemon (one run per task at a time)."""

    def __init__(self, runtime: Any) -> None:
        self.rt = runtime
        self._running: dict[str, asyncio.Task] = {}
        self._loop_task: asyncio.Task | None = None
        self._wake: asyncio.Event | None = None
        self._bus_hooked: bool = False

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _on_schedule_updated(self, event: dict[str, Any]) -> None:
        data = event.get("data") or {}
        if data.get("status") != "running":
            self.wake()

    def start(self) -> None:
        if self._wake is None:
            self._wake = asyncio.Event()
        bus = getattr(self.rt, "bus", None)
        if not self._bus_hooked and bus is not None and hasattr(bus, "on"):
            self._bus_hooked = True
            bus.on("schedule_updated", self._on_schedule_updated)
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
        for t in list(self._running.values()):
            t.cancel()

    async def _loop(self) -> None:
        await asyncio.sleep(5)
        while True:
            wait_s = 15.0
            try:
                now = time.time()
                soonest = 0.0
                for task in self.rt.db.list_scheduled_tasks():
                    if not task["enabled"] or not task["next_run_ts"]:
                        continue
                    if task["next_run_ts"] > now:
                        if not soonest or task["next_run_ts"] < soonest:
                            soonest = task["next_run_ts"]
                        continue
                    if task["id"] in self._running:
                        continue
                    self.run_now(task["id"])
                if soonest:
                    wait_s = max(0.5, min(15.0, soonest - now))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Scheduler tick failed: %s", exc)
            if self._wake is not None:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=wait_s)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(wait_s)

    def run_now(self, task_id: str) -> bool:
        if task_id in self._running:
            return False
        t = asyncio.create_task(self._run(task_id))
        self._running[task_id] = t
        t.add_done_callback(lambda _t, k=task_id: self._running.pop(k, None))
        return True

    def is_running(self, task_id: str) -> bool:
        return task_id in self._running

    def cancel_task(self, task_id: str) -> bool:
        t = self._running.get(task_id)
        if t and not t.done():
            t.cancel()
            return True
        return False

    def _ui_lang(self) -> str:
        kv = ""
        try:
            kv = str(self.rt.db.get_kv("ui_language", "") or "")
        except Exception:
            pass
        return _norm_lang_code(kv) or _norm_lang_code(str(self.rt_setting("app.language", "en") or "en")) or "en"

    def _build_contact_context(self, task: dict[str, Any]) -> tuple[str, str, str]:
        """Return (who, target_lang, recent_conversation_block) for an AI contact task."""
        db = self.rt.db
        names: list[str] = []
        primary_contact: dict[str, Any] | None = None
        conv_blocks: list[str] = []
        prev_run_ts = float(task.get("last_run_ts") or 0)
        for cid in message_targets(task):
            c = db.get_contact(cid)
            if not c:
                continue
            if primary_contact is None:
                primary_contact = c
            names.append(c["name"])
            recent = db.get_recent_messages(db.contact_scope(cid), limit=8)
            if not recent:
                continue
            lines: list[str] = []
            has_new_reply = False
            for m in recent:
                role = m.get("sender_role") or ""
                txt = (m.get("content") or "").strip()
                if not txt:
                    continue
                # Strip previous automated footer so it doesn't clutter the AI's context
                if "\n\n───\n" in txt:
                    txt = txt.split("\n\n───\n", 1)[0].strip()
                ts_val = float(m.get("created_ts") or 0)
                tstr = datetime.fromtimestamp(ts_val).strftime("%H:%M") if ts_val else ""
                if role == "contact":
                    is_fresh = prev_run_ts > 0 and ts_val >= (prev_run_ts - 5)
                    if is_fresh:
                        has_new_reply = True
                    tag = f"NEW REPLY FROM {c['name']}" if is_fresh else c["name"]
                    lines.append(f"- [{tag} {tstr}]: {txt[:300]}")
                else:
                    lines.append(f"- [Sent {tstr}]: {txt[:200]}")
            if lines:
                hdr = f"Recent conversation with {c['name']}" + (" (RECIPIENT REPLIED — READ CAREFULLY!)" if has_new_reply else "")
                conv_blocks.append(f"[{hdr}:\n" + "\n".join(lines) + "\n]")
        who = ", ".join(names) or "contact"
        ui_lang = self._ui_lang()
        prompt = task.get("prompt") or ""
        # Language priority: explicit language request in prompt > recipient's own language > prompt language > UI language
        lang = (
            explicit_lang_request(prompt)
            or resolve_recipient_lang(db, primary_contact, prompt_text=prompt, ui_lang=ui_lang)
        )
        return who, lang, "\n".join(conv_blocks)

    async def _ensure_session(self, task: dict[str, Any]) -> str:
        db = self.rt.db
        sid = task.get("session_id") or ""
        if sid and db.get_session(sid):
            return sid
        pid = "ass" if is_contact_task(task) else (task.get("persona_id") or "age")
        no_auto_ws = bool(task.get("workspace_dir")) or is_contact_task(task) or pid == "ass"
        sess = db.create_session(
            pid,
            title=f"⏰ {task['name']}"[:60],
            workspace_dir=task.get("workspace_dir") or "",
            auto_workspace=False if no_auto_ws else None,
        )
        db.update_scheduled_task(task["id"], session_id=sess["id"])
        await self.rt.bus.publish("session_updated", {"persona_id": pid, "session": sess})
        return sess["id"]

    async def _run(self, task_id: str) -> None:
        db = self.rt.db
        task = db.get_scheduled_task(task_id)
        if not task:
            return
        started = time.time()
        # Next slot is computed from now, so a missed run (computer asleep) runs once, not many times
        min_sec = min_seconds_for_task(task)
        try:
            nxt = next_run(task["schedule"], started, min_seconds=min_sec)
        except ScheduleError:
            nxt = 0.0
        db.update_scheduled_task(task_id, last_run_ts=started, next_run_ts=nxt, last_status="running",
                                 enabled=bool(task["enabled"]) and nxt > 0)
        await self.rt.bus.publish("schedule_updated", {"id": task_id, "status": "running"})
        status, result = "ok", ""
        try:
            if task.get("persona_id") == MESSAGE_RUNNER:
                status, result = await self._send_timed_message(task)
                return
            contact_delivery = is_contact_task(task)
            sid = await self._ensure_session(task)
            # Contacts wall: dynamic contact tasks always run on the local Assistant ("ass")
            persona = self.rt.personas.get("ass" if contact_delivery else (task.get("persona_id") or "age"))
            if contact_delivery:
                who, msg_lang, conv_block = self._build_contact_context(task)
                lang_name = _LANG_NAMES.get(msg_lang, "English")
                fmt_rules = format_prompt_rules(task.get("msg_format", "auto"))
                allow_stop = bool(task.get("allow_stop", True))
                stop_rule = (
                    f"RECIPIENT STOP LISTENING (HIGHEST PRIORITY): Look at the recent conversation with {who} below. "
                    "If the recipient asked you to stop, be quiet, stop messaging/talking, or expressed irritation/rejection "
                    "(in ANY language, e.g. 'sus artık', 'konuşmayı kes', 'yazma', 'yeter', 'durdur', 'stop', 'shut up', 'leave me alone'), "
                    f"output ONLY `{STOP_TASK_TOKEN}` followed by ONE short polite goodbye sentence in {lang_name}. "
                    "The system will send your goodbye once and immediately stop this scheduled task.\n"
                    if allow_stop
                    else ""
                )
                header = (
                    f"[SCHEDULED AI MESSAGE to {who} — runs {describe(task['schedule'])}.\n"
                    f"CRITICAL LANGUAGE RULE: Write your ENTIRE message in {lang_name} (matching the instruction below) "
                    "unless the instruction explicitly asks for another language.\n"
                    f"{fmt_rules}\n"
                    "MESSENGER STYLE: Use clean emojis, short lines, and `•` bullets. Never use Markdown tables or `###` headers. "
                    "Do NOT add any schedule/stop footer yourself — the system appends it automatically when enabled.\n"
                    "TOOLS & FRESHNESS: Use tools (such as web_search) to gather real, fresh information. "
                    "Do NOT call send_message_to_contact or schedule_contact_message — the scheduler sends your final reply directly. "
                    "Never repeat an item you already sent.\n"
                    "CONVERSATION LISTENING: If the recipient replied with a question, preference, or comment in the recent "
                    "conversation below, acknowledge and respond to it naturally.\n"
                    f"{stop_rule}"
                    "Output ONLY the final message text to send (no meta commentary, no placeholder text).]"
                )
                run_text = f"{header}\n\n{conv_block}\n\nInstruction:\n{task['prompt']}" if conv_block else f"{header}\n\nInstruction:\n{task['prompt']}"
            else:
                header = (
                    f"[SCHEDULED TASK \"{task['name']}\" — runs {describe(task['schedule'])}. It started by itself; the "
                    "user is probably not watching. Do the task completely, then reply with a short report of the "
                    "result. Do not ask questions; if something needs a decision, say so in the report.]"
                )
                run_text = f"{header}\n\n{task['prompt']}"
            run_id = await self.rt.start_chat_run(
                persona=persona,
                text=run_text,
                session_id=sid,
                permission_mode="auto",
                sender_name="⏰ Scheduler",
                user_meta={"scheduled_task": task_id},
            )
            if not run_id:
                status, result = "skipped", "Could not start (local GPU is off and the chat uses a local model)."
            else:
                deadline = time.time() + float(self.rt_setting("scheduler.max_run_minutes", 30)) * 60
                while time.time() < deadline and run_id in self.rt._live_runs:
                    await asyncio.sleep(2)
                if run_id in self.rt._live_runs:
                    status, result = "timeout", "The run took too long and is still going; see its chat."
                else:
                    scope = db.persona_scope(persona.id, sid)
                    last = [m for m in db.get_recent_messages(scope, limit=4) if m["sender_role"] != "user"]
                    result = (last[-1]["content"] if last else "") or "(no reply)"
                    meta = (last[-1].get("meta") or {}) if last else {}
                    if isinstance(meta, dict) and (meta.get("error") or meta.get("cancelled")):
                        status = "error"
                    elif contact_delivery and status == "ok" and result.strip() and result != "(no reply)":
                        cur = db.get_scheduled_task(task_id)
                        was_stopped = (
                            not cur
                            or cur.get("last_status") == "stopped_by_recipient"
                            or (bool(task.get("enabled")) and nxt > 0 and not cur.get("enabled"))
                        )
                        if was_stopped:
                            status = cur.get("last_status") if cur and cur.get("last_status") else "cancelled"
                            result = (cur.get("last_result") if cur else "") or "Stopped before sending."
                        elif STOP_TASK_TOKEN in result and bool(cur.get("allow_stop", True)):
                            goodbye = result.replace(STOP_TASK_TOKEN, "").strip()
                            if goodbye:
                                await self._send_timed_message(
                                    {**cur, "prompt": goodbye},
                                    sender_role="agent",
                                    append_footer=False,
                                )
                            db.update_scheduled_task(task_id, enabled=False)
                            status = "stopped_by_recipient"
                            result = f"Stopped after recipient reply.{(' ' + goodbye) if goodbye else ''}"
                        else:
                            send_status, send_report = await self._send_timed_message(
                                {**cur, "prompt": result.strip()},
                                sender_role="agent",
                                append_footer=True,
                            )
                            if send_status != "ok":
                                status = "error"
                                result = f"{result.strip()}\n\n[{send_report}]"
        except asyncio.CancelledError:
            cur_after = db.get_scheduled_task(task_id)
            if cur_after and cur_after.get("last_status") == "stopped_by_recipient":
                status = "stopped_by_recipient"
                result = cur_after.get("last_result") or "Stopped by recipient."
            else:
                status, result = "cancelled", "Stopped."
            raise
        except Exception as exc:
            log.warning("Scheduled task %s failed: %s", task_id, exc)
            status, result = "error", f"{type(exc).__name__}: {exc}"
        finally:
            cur_fin = db.get_scheduled_task(task_id)
            if cur_fin and cur_fin.get("last_status") == "stopped_by_recipient" and status != "stopped_by_recipient":
                status = "stopped_by_recipient"
                result = cur_fin.get("last_result") or result
            db.update_scheduled_task(task_id, last_status=status, last_result=result[:2000])
            await self.rt.bus.publish("schedule_updated", {"id": task_id, "status": status})
        if not is_contact_task(task) and task.get("persona_id") != MESSAGE_RUNNER:
            await self._deliver(task, status, result)

    async def _send_timed_message(
        self,
        task: dict[str, Any],
        *,
        sender_role: str = "owner",
        append_footer: bool = True,
    ) -> tuple[str, str]:
        """Send the task's text to each contact in `deliver` ("contacts:<id>,<id>")."""
        from core.models import OutboundMessage

        ids = message_targets(task)
        sent, problems = 0, []
        show_footer = bool(append_footer and task.get("allow_stop", True) and is_repeating(task.get("schedule") or ""))
        ui_lang = self._ui_lang()
        task_id = str(task.get("id") or "")
        for cid in ids:
            contact = self.rt.db.get_contact(cid)
            if not contact or not contact.get("identities"):
                problems.append(f"{cid}: contact no longer exists")
                continue
            ident = contact["identities"][0]
            why = self.rt.channels.send_problem(ident["channel"])
            if why:
                problems.append(f"{contact['name']}: {why}")
                continue
            body = str(task.get("prompt") or "")
            # Footer & Stop button strictly follow the recipient's own language (falling back to sent message -> UI language)
            msg_lang = resolve_recipient_lang(self.rt.db, contact, sent_text=body, ui_lang=ui_lang)
            is_tg_bot = ident["channel"] == "telegram" and not str(ident["external_id"]).startswith("tg:")
            text = body
            buttons: list[dict[str, str]] = []
            if show_footer:
                text = body + contact_stop_footer(task["schedule"], lang=msg_lang, channel="telegram" if is_tg_bot else ident["channel"])
                if is_tg_bot and task_id:
                    buttons = [{"text": stop_button_label(msg_lang), "callback_data": f"sched_stop:{task_id}:{cid}"}]
            ok = await self.rt.channels.send_outbound(
                OutboundMessage(
                    channel=ident["channel"],
                    target_external_id=ident["external_id"],
                    text=text,
                    reply_buttons=buttons,
                    meta={"scheduled_task_id": task_id} if task_id else {},
                ),
                contact_id=cid,
                sender_role=sender_role,
            )
            if ok:
                sent += 1
            else:
                problems.append(f"{contact['name']}: not sent")
        result = f"Sent to {sent} of {len(ids)}." + ("\n" + "\n".join(problems) if problems else "")
        return ("ok" if sent == len(ids) and ids else "error"), result

    def rt_setting(self, key: str, default: Any) -> Any:
        from config.settings import settings

        return settings.get(key, default)

    async def _deliver(self, task: dict[str, Any], status: str, result: str) -> None:
        ch = (task.get("deliver") or "").strip().lower()
        if ch not in CHANNELS:
            return
        target = self.rt.db.get_kv(f"owner_target:{ch}", "")
        if not target:
            log.info("Scheduled task %s: no %s chat with you known yet (send Blob a message there once)", task["id"], ch)
            self.rt.db.update_scheduled_task(
                task["id"], last_result=(result + f"\n\n(Not sent to {ch}: message Blob Assistant there once so it knows your chat.)")[:2000]
            )
            return
        from core.models import OutboundMessage

        icon = "⏰" if status == "ok" else "⚠️"
        text = f"{icon} {task['name']}\n\n{result}"[:3900]
        try:
            await self.rt.channels.send_outbound(OutboundMessage(channel=ch, target_external_id=str(target), text=text))
        except Exception as exc:
            log.warning("Scheduled task %s: sending to %s failed: %s", task["id"], ch, exc)
