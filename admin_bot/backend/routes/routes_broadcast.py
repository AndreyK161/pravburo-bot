import asyncio
import aiohttp
import html
import json
import random
import re
import logging
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Annotated, Awaitable, Callable
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramAPIError
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from vkbottle.exception_factory import VKAPIError
from vkbottle.tools import PhotoMessageUploader
from vkbottle import Keyboard, OpenLink

from broadcast_video import parse_video_note_input, probe_video

import bot_client
import database
from config import BROADCAST_MAX_CONCURRENCY, BROADCAST_RATE_PER_SECOND

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/broadcast", tags=["broadcast"])

# Ограничение Telegram на длину подписи к фото — у обычного текстового
# сообщения лимит намного больше (4096), поэтому проверяем только с картинкой.
MAX_PHOTO_CAPTION_LENGTH = 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}

# Платформа — белый список, имя таблицы нельзя подставлять в SQL как есть.
PLATFORM_TABLES = {"tg": "tg_users", "vk": "vk_users"}

# VK messages.send кидает эти коды, когда пользователь запретил сообщения
# сообщества (в чёрном списке / не разрешил личные сообщения) — это аналог
# TelegramForbiddenError, а не разовый сбой сети.
VK_BLOCKED_ERROR_CODES = {900, 901, 902}

_VK_LINK_RE = re.compile(r'<a\s+href="([^"]*)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _vk_link_replacement(m: re.Match) -> str:
    # VK Bot API не рендерит <a> и не делает текст ссылки кликабельным — в отличие
    # от Telegram, где та же разметка остаётся <a href="...">слово</a> как есть.
    # Поэтому для VK текст ссылки (слово, на которое кликали в редакторе) отбрасываем
    # целиком и оставляем только голый URL — VK сам подсвечивает http(s)-ссылки
    # в обычном тексте и делает их кликабельными без всякой разметки.
    return f"{m.group(1)} "


def html_to_vk_text(text: str) -> str:
    """Грубо переводит Telegram-HTML редактора рассылок в обычный текст для VK —
    VK Bot API messages.send не рендерит произвольную HTML-разметку."""
    text = _VK_LINK_RE.sub(_vk_link_replacement, text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    return text.strip()

# Рассылка на тысячи получателей идёт минутами — держать HTTP-запрос
# открытым всё это время нельзя (упрётся в таймаут nginx/браузера).
# Поэтому отправка уходит в фоновую задачу, а статус отдаём отдельным
# эндпоинтом по опросу. Хранилище в памяти процесса — процесс один,
# рестарт админки не проблема (просто рассылка начнётся заново вручную).
BROADCASTS: dict[str, dict] = {}


def _parse_broadcast_buttons(value: str, send_vk: bool = False) -> list[dict[str, str]]:
    try:
        buttons = json.loads(value)
    except ValueError:
        raise HTTPException(status_code=422, detail="Некорректный список кнопок")
    if not isinstance(buttons, list):
        raise HTTPException(status_code=422, detail="Кнопки должны быть списком")
    if send_vk and len(buttons) > 30:
        raise HTTPException(status_code=422, detail="Для ВК можно добавить не больше 30 кнопок")
    result = []
    for button in buttons:
        if not isinstance(button, dict):
            raise HTTPException(status_code=422, detail="Укажите текст и ссылку для каждой кнопки")
        text, url = button.get("text"), button.get("url")
        if not isinstance(text, str) or not isinstance(url, str) or not text.strip() or not url.strip():
            raise HTTPException(status_code=422, detail="Укажите текст и ссылку для каждой кнопки")
        try:
            parsed = urlsplit(url.strip())
            valid_url = parsed.scheme in ("http", "https") and bool(parsed.hostname)
        except ValueError:
            valid_url = False
        if not valid_url:
            raise HTTPException(status_code=422, detail="Ссылка кнопки должна начинаться с http:// или https://")
        result.append({"text": text.strip(), "url": url.strip()})
    return result


class _TelegramTextParser(HTMLParser):
    """Count decoded message text, excluding formatting tags and link targets."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str):
        self.parts.append(data)


def telegram_text_length(text: str) -> int:
    parser = _TelegramTextParser()
    parser.feed(text)
    parser.close()
    return len("".join(parser.parts))


async def _parse_broadcast_input(
    text: str,
    tag_id: str,
    send_tg: bool,
    send_vk: bool,
    image: UploadFile | None,
    *, allow_empty_text: bool = False,
) -> tuple[str, int | None, bool, bool, bytes | None, str | None]:
    text = text.strip()
    if not text and not allow_empty_text:
        raise HTTPException(status_code=422, detail="Текст сообщения не может быть пустым")
    if not send_tg and not send_vk:
        raise HTTPException(status_code=422, detail="Выберите хотя бы одну платформу для рассылки")

    tag_id_value = int(tag_id) if tag_id else None

    image_bytes: bytes | None = None
    image_filename: str | None = None
    if image is not None and image.filename:
        if image.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(status_code=422, detail="Изображение должно быть JPEG, PNG или WEBP")
        caption_length = telegram_text_length(text) if send_tg else 0
        if send_tg and caption_length > MAX_PHOTO_CAPTION_LENGTH:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"С изображением текст не может быть длиннее {MAX_PHOTO_CAPTION_LENGTH} символов "
                    f"(сейчас {caption_length}, без HTML-разметки) — так ограничивает Telegram"
                ),
            )
        image_bytes = await image.read()
        image_filename = image.filename

    return text, tag_id_value, send_tg, send_vk, image_bytes, image_filename


@router.post("")
async def start_broadcast(
    text: str = Form(""),
    tag_id: str = Form(""),
    send_tg: bool = Form(True),
    send_vk: bool = Form(False),
    image: UploadFile | None = File(None),
    buttons: str = Form("[]"),
    message_type: Annotated[str, Form()] = "message",
    video_note: Annotated[UploadFile | None, File()] = None,
):
    video_note_bytes, video_note_filename = await parse_video_note_input(
        message_type, video_note, image, send_tg, send_vk, text
    )
    if message_type == "video" and telegram_text_length(text) > MAX_PHOTO_CAPTION_LENGTH:
        raise HTTPException(422, "Подпись к видео не может быть длиннее 1024 символов без HTML-разметки")
    button_list = _parse_broadcast_buttons(buttons, send_vk)
    text, tag_id_value, send_tg, send_vk, image_bytes, image_filename = await _parse_broadcast_input(
        text, tag_id, send_tg, send_vk, image, allow_empty_text=video_note_bytes is not None
    )

    recipients = await _fetch_recipients(tag_id_value, send_tg, send_vk)

    broadcast_id = uuid.uuid4().hex
    progress = {
        "total": len(recipients),
        "sent": 0,
        "blocked": 0,
        "failed": 0,
        "done": False,
        "errors": [],
    }
    BROADCASTS[broadcast_id] = progress

    async def on_progress(sent: int, blocked: int, failed: int) -> None:
        progress["sent"] = sent
        progress["blocked"] = blocked
        progress["failed"] = failed

    async def on_done() -> None:
        progress["done"] = True

    asyncio.create_task(_run_broadcast(
        recipients, text, image_bytes, image_filename, on_progress, on_done, buttons=button_list, errors=progress["errors"],
        video_note_bytes=video_note_bytes, video_note_filename=video_note_filename, video_is_round=message_type != "video"
    ))

    return {"broadcast_id": broadcast_id, "total": len(recipients)}


async def _fetch_recipients(tag_id: int | None, send_tg: bool, send_vk: bool) -> list[tuple[str, int, int]]:
    platforms = [p for p, enabled in (("tg", send_tg), ("vk", send_vk)) if enabled]
    if not platforms:
        return []

    tag_filter = " WHERE tag_id = $1" if tag_id is not None else ""
    selects = [
        f"SELECT '{platform}' AS platform, user_id, chat_id FROM {PLATFORM_TABLES[platform]}{tag_filter}"
        for platform in platforms
    ]
    query = " UNION ALL ".join(selects)
    params = [tag_id] if tag_id is not None else []

    async with database.DB_POOL.acquire() as conn:
        rows = await conn.fetch(query, *params)
    return [(row["platform"], row["user_id"], row["chat_id"]) for row in rows]


async def _upload_vk_broadcast_photo(api, image_bytes: bytes, peer_id: int) -> str:
    server = (await api.request("photos.getMessagesUploadServer", {"peer_id": peer_id}))["response"]
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        content_type, extension = "image/png", ".png"
    elif image_bytes.startswith(b"\xff\xd8"):
        content_type, extension = "image/jpeg", ".jpg"
    elif image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
        content_type, extension = "image/webp", ".webp"
    else:
        raise VKAPIError[100](error_msg="Файл не распознан как JPEG, PNG или WEBP")
    # Use an explicit multipart filename and content type. The upload endpoint
    # must return photo/server/hash before photos.saveMessagesPhoto can be called.
    upload_filename = "broadcast" + extension
    form = aiohttp.FormData()
    form.add_field("photo", image_bytes, filename=upload_filename, content_type=content_type)
    raw = await api.http_client.request_text(
        server["upload_url"], method="POST", data=form, timeout=30,
    )
    try:
        uploaded = json.loads(raw)
    except (ValueError, TypeError):
        raise VKAPIError[100](error_msg="Сервер загрузки ВК вернул некорректный ответ") from None
    if (not isinstance(uploaded, dict) or not uploaded.get("photo")
            or uploaded["photo"] == "[]" or not uploaded.get("server") or not uploaded.get("hash")):
        raise VKAPIError[100](error_msg="ВК не принял изображение: сервер загрузки не вернул photo/server/hash. Попробуйте JPEG или PNG")
    saved = (await api.request("photos.saveMessagesPhoto", {
        key: uploaded[key] for key in ("photo", "server", "hash")
    }))["response"]
    if not saved:
        raise VKAPIError[100](error_msg="ВК не вернул сохранённую фотографию")
    photo = saved[0]
    return PhotoMessageUploader.generate_attachment_string(
        "photo", photo["owner_id"], photo["id"], photo.get("access_key"),
    )


async def _run_broadcast(
    recipients: list[tuple[str, int, int]],
    text: str,
    image_bytes: bytes | None,
    image_filename: str | None,
    on_progress: Callable[[int, int, int], Awaitable[None]],
    on_done: Callable[[], Awaitable[None]],
    *,
    buttons: list[dict[str, str]] | None = None,
    errors: list[str] | None = None,
    video_note_bytes: bytes | None = None,
    video_note_filename: str | None = None,
    video_is_round: bool = True,
) -> None:
    if not recipients:
        await on_done()
        return

    video_info = {}
    if video_note_bytes is not None and not video_is_round:
        try:
            video_info = await probe_video(video_note_bytes, round_video=False)
        except Exception as exc:
            logger.exception("Video metadata lookup failed")
            if errors is not None:
                errors.append(getattr(exc, "detail", "Ошибка проверки видео"))
            await on_progress(0, 0, len(recipients))
            await on_done()
            return
    sent = 0
    blocked = 0
    failed = 0

    vk_text = html_to_vk_text(text)
    tg_keyboard = None
    vk_keyboard = None
    if buttons:
        tg_keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=button["text"], url=button["url"])] for button in buttons
        ])
        if any(platform == "vk" for platform, _, _ in recipients):
            keyboard = Keyboard(inline=True)
            per_row = max(1, (len(buttons) + 5) // 6)
            for index, button in enumerate(buttons):
                if index and index % per_row == 0:
                    keyboard.row()
                keyboard.add(OpenLink(label=button["text"], link=button["url"]))
            vk_keyboard = keyboard.get_json()

    # Загружаем картинку в Telegram/VK один раз, дальше рассылаем по её file_id/
    # attachment-строке — иначе на каждого из тысяч получателей заново гнали бы те же байты.
    photo_file_id: str | None = None
    video_note_file_id: str | None = None
    video_upload_lock = asyncio.Lock()
    vk_photo_attachment: str | None = None
    # Ограничивает число одновременных запросов к Telegram/VK — защита от
    # лавины in-flight запросов, если API вдруг начнёт отвечать медленно.
    semaphore = asyncio.Semaphore(BROADCAST_MAX_CONCURRENCY)

    async def mark_blocked(platform: str, user_id: int) -> None:
        table = PLATFORM_TABLES[platform]
        async with database.DB_POOL.acquire() as conn:
            await conn.execute(
                f"UPDATE {table} SET is_blocked = true, updated_at = now() WHERE user_id = $1", user_id
            )

    async def send_one_tg(chat_id: int) -> None:
        nonlocal photo_file_id, video_note_file_id
        if video_note_bytes is not None:
            # Even if the first recipient blocked the bot, upload once before fan-out.
            async with video_upload_lock:
                if video_note_file_id is None:
                    upload = BufferedInputFile(video_note_bytes, filename=video_note_filename or "video.mp4")
                    if video_is_round:
                        message = await bot_client.bot.send_video_note(chat_id, video_note=upload, reply_markup=tg_keyboard, request_timeout=300)
                        video_note_file_id = message.video_note.file_id
                    else:
                        message = await bot_client.bot.send_video(chat_id, video=upload, caption=text or None,
                            parse_mode="HTML", reply_markup=tg_keyboard, supports_streaming=True, request_timeout=300, **video_info)
                        video_note_file_id = message.video.file_id
                    return
            if video_is_round:
                await bot_client.bot.send_video_note(chat_id, video_note=video_note_file_id, reply_markup=tg_keyboard, request_timeout=300)
            else:
                await bot_client.bot.send_video(chat_id, video=video_note_file_id, caption=text or None,
                    parse_mode="HTML", reply_markup=tg_keyboard, supports_streaming=True, request_timeout=300, **video_info)
        elif image_bytes is not None:
            photo = photo_file_id or BufferedInputFile(image_bytes, filename=image_filename)
            message = await bot_client.bot.send_photo(
                chat_id, photo=photo, caption=text, parse_mode="HTML", reply_markup=tg_keyboard
            )
            if photo_file_id is None:
                photo_file_id = message.photo[-1].file_id
        else:
            await bot_client.bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=tg_keyboard)

    async def send_one_vk(chat_id: int) -> None:
        nonlocal vk_photo_attachment
        kwargs = {"peer_id": chat_id, "message": vk_text, "random_id": random.getrandbits(31)}
        if vk_keyboard is not None:
            kwargs["keyboard"] = vk_keyboard
        if image_bytes is not None:
            if vk_photo_attachment is None:
                vk_photo_attachment = await _upload_vk_broadcast_photo(
                    bot_client.vk_api, image_bytes, chat_id
                )
            kwargs["attachment"] = vk_photo_attachment
        await bot_client.vk_api.messages.send(**kwargs)

    def report_error(platform: str, reason: str) -> None:
        # Never include request_params: VK puts access tokens and message text there.
        from config import VK_TOKEN
        reason = reason.replace(VK_TOKEN, "[секрет скрыт]") if VK_TOKEN else reason
        reason = re.sub(r"https?://\S+", "[ссылка скрыта]", reason)
        detail = f"{platform.upper()}: {reason[:300]}"
        logger.warning("Broadcast delivery failed: %s", detail)
        if errors is not None and detail not in errors and len(errors) < 5:
            errors.append(detail)

    async def send_with_retry(platform: str, user_id: int, chat_id: int) -> None:
        nonlocal sent, blocked, failed
        try:
            if platform == "tg":
                try:
                    await send_one_tg(chat_id)
                except TelegramRetryAfter as e:
                    await asyncio.sleep(e.retry_after)
                    await send_one_tg(chat_id)
            else:
                await send_one_vk(chat_id)
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
            await mark_blocked(platform, user_id)
        except TelegramAPIError as e:
            failed += 1
            report_error(platform, type(e).__name__)
        except VKAPIError as e:
            if e.code in VK_BLOCKED_ERROR_CODES:
                blocked += 1
                await mark_blocked(platform, user_id)
            else:
                failed += 1
                report_error(platform, f"код {e.code} — {e.error_msg}")
        except Exception as e:
            # Любая непредвиденная ошибка (например, VK_TOKEN не настроен и
            # vk_api падает с TypeError, а не VKAPIError) не должна ронять всю
            # фоновую рассылку молча — иначе on_done() никогда не вызовется,
            # и прогресс в админке зависнет навсегда на "0 из N".
            failed += 1
            report_error(platform, type(e).__name__)
        await on_progress(sent, blocked, failed)

    async def worker(platform: str, user_id: int, chat_id: int) -> None:
        async with semaphore:
            await send_with_retry(platform, user_id, chat_id)

    # Первого получателя отправляем отдельно и ждём результата: если есть
    # картинка, нужно успеть получить её file_id до того, как остальные
    # задачи стартуют параллельно — иначе каждая из них попытается заново
    # закачать те же байты вместо переиспользования уже загруженного файла.
    first_platform, first_user_id, first_chat_id = recipients[0]
    await send_with_retry(first_platform, first_user_id, first_chat_id)

    # Запускаем отправки с ограничением по темпу (не быстрее лимита Telegram
    # на новые сообщения в секунду), но не ждём ответа перед стартом
    # следующей — задержка сети у разных запросов перекрывается.
    min_interval = 1 / BROADCAST_RATE_PER_SECOND
    tasks = []
    for platform, user_id, chat_id in recipients[1:]:
        tasks.append(asyncio.create_task(worker(platform, user_id, chat_id)))
        await asyncio.sleep(min_interval)

    if tasks:
        await asyncio.gather(*tasks)

    await on_done()


@router.post("/schedule")
async def schedule_broadcast(
    text: str = Form(""),
    tag_id: str = Form(""),
    send_tg: bool = Form(True),
    send_vk: bool = Form(False),
    scheduled_at: str = Form(...),
    image: UploadFile | None = File(None),
    buttons: str = Form("[]"),
    message_type: Annotated[str, Form()] = "message",
    video_note: Annotated[UploadFile | None, File()] = None,
):
    video_note_bytes, video_note_filename = await parse_video_note_input(
        message_type, video_note, image, send_tg, send_vk, text
    )
    if message_type == "video" and telegram_text_length(text) > MAX_PHOTO_CAPTION_LENGTH:
        raise HTTPException(422, "Подпись к видео не может быть длиннее 1024 символов без HTML-разметки")
    button_list = _parse_broadcast_buttons(buttons, send_vk)
    text, tag_id_value, send_tg, send_vk, image_bytes, image_filename = await _parse_broadcast_input(
        text, tag_id, send_tg, send_vk, image, allow_empty_text=video_note_bytes is not None
    )

    try:
        scheduled_at_value = datetime.fromisoformat(scheduled_at)
    except ValueError:
        raise HTTPException(status_code=422, detail="Некорректный формат даты/времени")
    if scheduled_at_value.tzinfo is None:
        scheduled_at_value = scheduled_at_value.astimezone()
    if scheduled_at_value <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="Время рассылки должно быть в будущем")

    broadcast_id = uuid.uuid4()
    async with database.DB_POOL.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO scheduled_broadcasts
                (id, text, tag_id, send_tg, send_vk, image_bytes, image_filename, scheduled_at, buttons, video_note_bytes, video_note_filename, video_is_round)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10, $11, $12)
            """,
            broadcast_id, text, tag_id_value, send_tg, send_vk, image_bytes, image_filename, scheduled_at_value,
            json.dumps(button_list, ensure_ascii=False), video_note_bytes, video_note_filename, message_type != "video",
        )

    return {"id": str(broadcast_id)}


@router.get("/scheduled")
async def list_scheduled_broadcasts():
    async with database.DB_POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT sb.id, sb.text, sb.tag_id, t.name AS tag_name, sb.send_tg, sb.send_vk,
                   sb.scheduled_at, sb.status, sb.total, sb.sent, sb.blocked, sb.failed, sb.created_at, sb.video_note_filename, sb.video_is_round
            FROM scheduled_broadcasts sb
            LEFT JOIN tags t ON t.id = sb.tag_id
            WHERE sb.status IN ('pending', 'sending')
               OR sb.created_at > now() - interval '1 day'
            ORDER BY sb.scheduled_at DESC
            """
        )
    return [dict(row) for row in rows]


@router.delete("/scheduled/{broadcast_id}")
async def cancel_scheduled_broadcast(broadcast_id: uuid.UUID):
    async with database.DB_POOL.acquire() as conn:
        result = await conn.execute(
            "UPDATE scheduled_broadcasts SET status = 'cancelled' WHERE id = $1 AND status = 'pending'",
            broadcast_id,
        )
    if result == "UPDATE 0":
        raise HTTPException(status_code=409, detail="Рассылку нельзя отменить — она уже отправляется или завершена")
    return {"ok": True}


# Должен идти после /schedule и /scheduled — иначе FastAPI матчит их сюда
# как {broadcast_id}, так как маршруты проверяются в порядке регистрации.
@router.get("/{broadcast_id}")
async def get_broadcast_status(broadcast_id: str):
    progress = BROADCASTS.get(broadcast_id)
    if progress is None:
        raise HTTPException(status_code=404, detail="Рассылка не найдена")
    return progress


async def check_due_broadcasts() -> None:
    async with database.DB_POOL.acquire() as conn:
        due = await conn.fetch(
            "SELECT id FROM scheduled_broadcasts WHERE status = 'pending' AND scheduled_at <= now()"
        )
        for row in due:
            broadcast_id = row["id"]
            claimed = await conn.execute(
                "UPDATE scheduled_broadcasts SET status = 'sending' WHERE id = $1 AND status = 'pending'",
                broadcast_id,
            )
            if claimed == "UPDATE 0":
                continue
            asyncio.create_task(_send_scheduled_broadcast(broadcast_id))


async def _send_scheduled_broadcast(broadcast_id: uuid.UUID) -> None:
    async with database.DB_POOL.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT text, tag_id, send_tg, send_vk, image_bytes, image_filename, buttons, video_note_bytes, video_note_filename, video_is_round "
            "FROM scheduled_broadcasts WHERE id = $1",
            broadcast_id,
        )

    recipients = await _fetch_recipients(row["tag_id"], row["send_tg"], row["send_vk"])

    async with database.DB_POOL.acquire() as conn:
        await conn.execute(
            "UPDATE scheduled_broadcasts SET total = $1 WHERE id = $2", len(recipients), broadcast_id
        )

    async def on_progress(sent: int, blocked: int, failed: int) -> None:
        async with database.DB_POOL.acquire() as conn:
            await conn.execute(
                "UPDATE scheduled_broadcasts SET sent = $1, blocked = $2, failed = $3 WHERE id = $4",
                sent, blocked, failed, broadcast_id,
            )

    async def on_done() -> None:
        async with database.DB_POOL.acquire() as conn:
            await conn.execute(
                "UPDATE scheduled_broadcasts SET status = 'done' WHERE id = $1", broadcast_id
            )

    buttons = row["buttons"]
    if isinstance(buttons, str):
        buttons = json.loads(buttons)
    await _run_broadcast(
        recipients, row["text"], row["image_bytes"], row["image_filename"], on_progress, on_done,
        buttons=buttons, video_note_bytes=row["video_note_bytes"], video_note_filename=row["video_note_filename"], video_is_round=row.get("video_is_round", True),
    )
