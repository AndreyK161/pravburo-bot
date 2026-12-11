"""Retryable delivery of already-committed starts. Never sends Telegram messages."""
import asyncio
import json
import logging
from datetime import datetime, timezone

import aiohttp
import database
from config import MARKETING_EVENTS_TOKEN, MARKETING_EVENTS_URL

logger = logging.getLogger(__name__)


async def initialize_tracking():
    # Fail before polling if the required migration was not applied.
    async with database.DB_POOL.acquire() as connection:
        await connection.execute("UPDATE telegram_start_tracking SET started_at=COALESCE(started_at,now()) WHERE singleton=TRUE")


async def sync_once(session, bot_id: int):
    async with database.DB_POOL.acquire() as connection:
        since = await connection.fetchval("SELECT started_at FROM telegram_start_tracking WHERE singleton=TRUE")
        pending = await connection.fetchval("SELECT count(*) FROM telegram_start_events WHERE delivered_at IS NULL AND bot_id=$1", bot_id)
        rows = await connection.fetch("""
            SELECT id,bot_id,analytics_id,occurred_at,raw_payload,attribution,is_new_user,attempts
            FROM telegram_start_events WHERE bot_id=$1 AND delivered_at IS NULL AND next_attempt_at<=now()
            ORDER BY recorded_at,id LIMIT 100
        """, bot_id)
    events = [{"id": str(row["id"]), "bot_id": row["bot_id"], "visitor_key": str(row["analytics_id"]),
        "occurred_at": row["occurred_at"].isoformat(), "raw_payload": row["raw_payload"],
        "attribution": json.loads(row["attribution"]) if isinstance(row["attribution"],str) else row["attribution"],
        "is_new_user": row["is_new_user"]} for row in rows]
    try:
        async with session.post(MARKETING_EVENTS_URL, json={"bot_id": bot_id, "tracking_since": since.isoformat(),
            "sent_at": datetime.now(timezone.utc).isoformat(), "pending_events": pending, "events": events},
            headers={"Authorization": "Bearer " + MARKETING_EVENTS_TOKEN}, allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError(f"Analytics HTTP {response.status}")
            result = await response.json()
        accepted = result.get("accepted_ids")
        expected = {event["id"] for event in events}
        if not isinstance(accepted,list) or set(accepted) != expected:
            raise ValueError("Invalid analytics acknowledgement")
    except (aiohttp.ClientError, TimeoutError, ValueError, RuntimeError) as error:
        # Never log headers, tokens, user IDs, payloads or external response bodies.
        logger.warning("Start event delivery failed: %s", type(error).__name__)
        async with database.DB_POOL.acquire() as connection:
            for row in rows:
                delay = min(3600, 15 * 2 ** min(row["attempts"],8))
                await connection.execute("""UPDATE telegram_start_events SET attempts=attempts+1,
                    next_attempt_at=now()+$2*interval '1 second' WHERE id=$1 AND delivered_at IS NULL""", row["id"],delay)
        return False
    if rows:
        async with database.DB_POOL.acquire() as connection:
            await connection.execute("UPDATE telegram_start_events SET delivered_at=now() WHERE id=ANY($1::uuid[])",
                                     [row["id"] for row in rows])
    return True


async def delivery_loop(bot_id: int):
    if not MARKETING_EVENTS_TOKEN:
        logger.warning("Start analytics delivery is not configured; events stay in PostgreSQL")
        return
    if not MARKETING_EVENTS_URL.startswith("https://"):
        logger.error("MARKETING_EVENTS_URL must use HTTPS; events stay in PostgreSQL")
        return
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        while True:
            try:
                await sync_once(session, bot_id)
            except Exception as error:
                logger.error("Start analytics queue unavailable: %s", type(error).__name__)
            await asyncio.sleep(15)
