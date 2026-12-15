"""Conservative biography selection and optional generic role localization."""
import re

from .maintenance import digest


def useful_biography(text):
    text = str(text or "").strip()
    if len(re.findall(r"[\u3400-\u9fff]", text)) < 12:
        return False
    if re.match(r"^(演员|导演|编剧|制片人|代表作|主要作品|作品列表)\s*[/／:：|]", text):
        return False
    return bool(re.search(r"[，。；！？]|出生|毕业|参演|出道|担任|执导|获得", text))


# A closed vocabulary prevents passing actor names, free text or titles to the model.
_NOUNS = set("""
passenger passengers pilot attendant stewardess driver guard officer policeman
policewoman detective nurse doctor waiter waitress bartender soldier reporter
journalist receptionist teacher student customer pedestrian bystander employee
worker clerk assistant secretary manager engineer scientist lawyer judge
captain agent bodyguard paramedic firefighter photographer
cashier technician mechanic cook chef surgeon prisoner extra
""".split())
_MODIFIERS = set("""
plane airplane airline flight train bus subway taxi truck car airport hotel
hospital school bank prison restaurant office security police military
army government secret special traffic emergency medical head chief senior
junior young elderly male female first second local
""".split())


def generic_role(value):
    words = str(value or "").lower().split()
    if not 1 <= len(words) <= 3 or words[-1] not in _NOUNS:
        return ""
    return " ".join(words) if all(w in _MODIFIERS for w in words[:-1]) else ""


async def translations(context, state, roles):
    if not context.config.get("translate_roles") or not roles:
        return {}
    async with state.translation_lock:
        maintenance = state.maintenance
        store = maintenance.store if maintenance and maintenance.cache_ready else None
        missing = []
        for role in sorted(roles):
            if role in state.translations:
                continue
            saved = maintenance.read("cache:role:" + digest(role)) if store else None
            if isinstance(saved, dict) and isinstance(saved.get("translation"), str):
                state.translations[role] = saved["translation"]
                state.cache_hits += 1
            else:
                missing.append(role)
        for start in range(0, len(missing), 20):
            if state.translation_unavailable or state.translation_batches >= 10:
                break
            batch = missing[start:start + 20]
            try:
                state.translation_batches += 1
                result = await context.media.translate_labels(batch)
                if not isinstance(result, dict):
                    raise ValueError("无效的翻译结果")
            except Exception as exc:
                state.translation_unavailable = True
                context.logger.warning("AI 角色翻译不可用，保留原文：%s", type(exc).__name__)
                break
            _apply_translations(context, state, store, batch, result)
        return state.translations


def _apply_translations(context, state, store, batch, result):
    for role in batch:
        value = str(result.get(role) or "").strip()
        if not re.fullmatch(r"[\u3400-\u9fff]{2,16}", value):
            value = ""
        state.translations[role] = value
        if store:
            try:
                store.set_cache(
                    "cache:role:" + digest(role), {"translation": value},
                    prefix="cache:", max_entries=1000, max_bytes=8 * 1024 * 1024,
                    ttl_seconds=86400 if value else 21600,
                )
            except Exception:
                context.logger.warning("未能保存角色翻译缓存")
