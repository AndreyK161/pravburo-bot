"""Attribution for links that open the bot's normal start scenario."""
import asyncio
import json
import logging
import re
from urllib.error import URLError
from urllib.request import urlopen

logger = logging.getLogger(__name__)
FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term")
BOT_BLOCKS = {
    "stas127", "stasplus", "stasarest", "stasvki",
    "flow127", "plus", "arest", "vki", "childrenpack",
    "consultation", "referral", "bailiffspack", "collectorspack",
    "mfcpack", "lawyerchecklist", "microloans", "paymentguide",
}
METADATA_URL = "https://prav-buro.ru/go/bot-metadata/"


def parse_marketing_start(args: str | None) -> dict[str, str] | None:
    if not args:
        return None
    parts = args.split("_")
    if parts[0] not in {"start", *BOT_BLOCKS} or not 4 <= len(parts) <= 6:
        return None
    values = parts[1:] + [""] * (6 - len(parts))
    if not all(values[:3]) or not all(re.fullmatch(r"[A-Za-z0-9-]*", value) for value in values):
        return None
    metadata = dict(zip(FIELDS, values))
    if parts[0] in BOT_BLOCKS:
        metadata["bot_block"] = parts[0]
    return metadata


def _fetch_metadata(link_id: str) -> dict[str, str]:
    with urlopen(METADATA_URL + link_id, timeout=5) as response:
        metadata = json.loads(response.read(65536))
    if not isinstance(metadata, dict) or not all(isinstance(metadata.get(key), str) for key in FIELDS):
        raise ValueError("Invalid marketing metadata")
    result = {key: metadata[key] for key in FIELDS}
    if isinstance(metadata.get("click_token"), str):
        result["click_token"] = metadata["click_token"]
    block = metadata.get("bot_block")
    if isinstance(block, str) and block in BOT_BLOCKS:
        result["bot_block"] = block
    return result


async def resolve_marketing_start(args: str | None) -> dict[str, str] | None:
    direct = parse_marketing_start(args)
    if direct is not None:
        return direct
    if args and re.fullmatch(r"click_[a-f0-9]{32}(?:_[a-z]+)?", args):
        try:
            return await asyncio.to_thread(_fetch_metadata, "click/" + args[6:38])
        except (URLError, OSError, ValueError):
            logger.warning("Could not resolve click metadata")
            # Keep the requested scenario even if link metadata is temporarily unavailable.
            suffix = args[39:]
            if suffix in BOT_BLOCKS:
                return {**dict.fromkeys(FIELDS, ""), "bot_block": suffix}
            return None
    if not args or not re.fullmatch(r"(?:startref|blockref)_[1-9][0-9]*", args):
        return None
    link_id = args.split("_", 1)[1]
    try:
        metadata = await asyncio.to_thread(_fetch_metadata, link_id)
        if args.startswith("startref_"):
            metadata.pop("bot_block", None)
        return metadata
    except (URLError, OSError, ValueError):
        # The original reference remains in source if the lookup is unavailable.
        logger.warning("Could not resolve marketing link %s", link_id)
        return None
