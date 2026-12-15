"""Read public wish entries; profile identifiers never become arbitrary URLs."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from hashlib import sha256
from typing import Any
from xml.etree import ElementTree as ET

from app.modules.plugins.runtime_services import http_client
from .._shared.season_title import explicit_season as explicit_season


def user_ids(value: Any) -> list[str]:
    parts = value if isinstance(value, list) else re.split(r"[\s,，]+", str(value or ""))
    users = list(dict.fromkeys(str(part).strip() for part in parts if str(part).strip()))
    if not users or len(users) > 30:
        raise ValueError("请填写 1–30 个豆瓣用户ID")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", user) for user in users):
        raise ValueError("豆瓣用户ID格式不正确，请填写ID而非网址")
    return users


def parse_feed(content: bytes, user: str, days: int, now: datetime, *, dated=False) -> list[dict[str, Any]]:
    if len(content) > 2 * 1024 * 1024:
        raise ValueError("豆瓣动态内容过大")
    root = ET.fromstring(content)
    if root.tag.rsplit("}", 1)[-1] not in {"rss", "RDF", "feed"}:
        raise ValueError("豆瓣动态未返回有效RSS")
    output = []
    entries = root.findall(".//{*}item") + root.findall(".//{*}entry")
    for entry in entries[:1000]:
        title = entry_text(entry, "title")
        if not title.startswith("想看"):
            continue
        link = entry_text(entry, "link")
        if not link:
            link = next((child.get("href", "") for child in entry if child.tag.rsplit("}", 1)[-1] == "link"), "")
        match = re.fullmatch(r"https?://(?:movie|www)\.douban\.com/subject/(\d+)/?(?:\?[^#]*)?", link)
        if not match or not recent(entry_text(entry, "pubDate") or entry_text(entry, "published") or entry_text(entry, "updated"), days, now):
            continue
        title = title[2:].strip(" ：:《》")
        if title:
            output.append({"title": title, "source_id": match[1], "account": user})
            if dated:
                output[-1]["published"] = entry_text(entry, "pubDate") or entry_text(entry, "published") or entry_text(entry, "updated")
    return output


def entry_text(entry: ET.Element, name: str) -> str:
    return str(entry.findtext(name) or entry.findtext("{*}" + name) or "").strip()


def recent(value: Any, days: int, now: datetime) -> bool:
    try:
        raw = str(value or "")
        published = datetime.fromisoformat(raw.replace("Z", "+00:00")) if re.match(r"^\d{4}-\d{2}-\d{2}T", raw) else parsedate_to_datetime(raw)
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        return now - timedelta(days=days) <= published <= now + timedelta(minutes=5)
    except (ValueError, TypeError, OverflowError):
        return False


async def read_user(user: str, days: int, *, proxy: bool, cache=None) -> list[dict[str, Any]]:
    key = sha256(f"{user}:{days}:{proxy}".encode()).hexdigest()
    previous = (cache.get(key) if cache else None) or {}
    headers = {"User-Agent": "Mozilla/5.0"}
    if previous.get("etag"):
        headers["If-None-Match"] = previous["etag"]
    if previous.get("modified"):
        headers["If-Modified-Since"] = previous["modified"]
    async with http_client(timeout=25, follow_redirects=False, headers=headers, use_application_proxy=proxy) as client:
        response = await client.get(f"https://www.douban.com/feed/people/{user}/interests")
        now = datetime.now(timezone.utc)
        if response.status_code == 304 and previous:
            rows = previous["rows"]
        else:
            response.raise_for_status()
            digest = sha256(response.content).hexdigest()
            rows = (previous["rows"] if previous.get("digest") == digest
                    else parse_feed(response.content, user, days, now, dated=True))
            if cache:
                updated = {"etag": response.headers.get("etag"), "modified": response.headers.get("last-modified"),
                           "digest": digest, "rows": rows}
                if previous != updated:
                    cache.put(key, updated, 86400)
        return [{k: v for k, v in row.items() if k != "published"}
                for row in rows if recent(row["published"], days, now)]


async def resolve_wish(media: Any, entry: dict[str, Any], *, cache=None) -> dict[str, Any] | None:
    # RSS already supplies an exact subject ID; keyword suggestions may omit it.
    key = "subject:" + str(entry["source_id"])
    detail = cache.get(key) if cache else None
    if detail is None:
        detail = await media.detail("douban", {
            "source_id": entry["source_id"], "media_type": "movie",
            "include_extensions": False, "include_library": False,
            "include_credits": False, "include_recommendations": False,
        })
    if not isinstance(detail, dict) or detail.get("source_key") != "douban":
        return None
    if str(detail.get("source_id") or "") != entry["source_id"]:
        return None
    kind = detail.get("media_type")
    if kind not in ("movie", "tv") or not detail.get("title"):
        return None
    # This gateway follows the configured recognition source, which may be TMDB.
    # Keep account, requested season and configured identity provider out of this shared detail.
    if cache and cache.get(key) is None:
        cache.put(key, {field: detail.get(field) for field in (
            "source_key", "source_id", "media_type", "title", "original_title"
        )}, 3600)
    identity = await media.resolve_identity(source="douban", source_id=entry["source_id"], media_type=kind)
    if not isinstance(identity, dict) or identity.get("media_type") != kind:
        return None
    if not all(identity.get(key) for key in ("source_key", "source_id", "title")):
        return None
    candidate = {**identity, "account": entry["account"], "board": entry["account"]}
    if kind == "tv":
        # Recognition can collapse a season-specific subject into a series.
        # Keep the wish's explicit target instead of guessing from that series.
        season = explicit_season(entry.get("title"), detail.get("title"), detail.get("original_title"))
        if season:
            candidate["season"] = season
    return candidate
