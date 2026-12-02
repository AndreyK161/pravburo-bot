"""Attribution for links that open the bot's normal start scenario."""
import asyncio
import json
import logging
import re
from urllib.error import URLError
from urllib.request import urlopen

logger = logging.getLogger(__name__)
FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term")
METADATA_URL = "https://prav-buro.ru/go/bot-metadata/"


def parse_marketing_start(args: str | None) -> dict[str, str] | None:
    if not args:
        return None
    parts = args.split("_")
    if parts[0] != "start" or not 4 <= len(parts) <= 6:
        return None
    values = parts[1:] + [""] * (6 - len(parts))
    if not all(values[:3]) or not all(re.fullmatch(r"[A-Za-z0-9-]*", value) for value in values):
        return None
    return dict(zip(FIELDS, values))


def _fetch_metadata(link_id: str) -> dict[str, str]:
    with urlopen(METADATA_URL + link_id, timeout=5) as response:
        metadata = json.loads(response.read(65536))
    if not isinstance(metadata, dict) or not all(isinstance(metadata.get(key), str) for key in FIELDS):
        raise ValueError("Invalid marketing metadata")
    return {key: metadata[key] for key in FIELDS}


async def resolve_marketing_start(args: str | None) -> dict[str, str] | None:
    direct = parse_marketing_start(args)
    if direct is not None:
        return direct
    if not args or not re.fullmatch(r"startref_[1-9][0-9]*", args):
        return None
    link_id = args.removeprefix("startref_")
    try:
        return await asyncio.to_thread(_fetch_metadata, link_id)
    except (URLError, OSError, ValueError):
        # The original reference remains in source if the lookup is unavailable.
        logger.warning("Could not resolve marketing link %s", link_id)
        return None
