import re
from typing import Any


def explicit_season(*titles: Any) -> str | None:
    seasons: set[int] = set()
    for title in titles:
        text = str(title or "")
        for value in re.findall(r"第\s*([0-9零〇一二两三四五六七八九十百]+)\s*季", text):
            if value.isascii() and value.isdigit():
                seasons.add(int(value))
            else:
                digits = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
                total = current = 0
                for char in value:
                    if char in "十百":
                        total += (current or 1) * (10 if char == "十" else 100)
                        current = 0
                    else:
                        current = current * 10 + (int(char) if char.isascii() else digits[char])
                seasons.add(total + current)
        seasons.update(int(value) for value in re.findall(r"(?<![A-Za-z0-9])S(\d{1,3})(?![A-Za-z0-9])", text, re.I))
        seasons.update(int(value) for value in re.findall(r"\bSeason\s+(\d+)\b", text, re.I))
    if not seasons:
        return None
    if len(seasons) != 1 or min(seasons) <= 0:
        # The host rejects this explicit conflict as season_ambiguous.
        return "ambiguous"
    return f"S{next(iter(seasons)):02d}"
