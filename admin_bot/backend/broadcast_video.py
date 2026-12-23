"""Validate uploaded video notes before starting or scheduling any delivery."""

import asyncio
import json
import math
import tempfile
from pathlib import Path

from fastapi import HTTPException, UploadFile

MAX_VIDEO_NOTE_BYTES = 50_000_000


async def validate_video_note(video: UploadFile) -> tuple[bytes, str]:
    if Path(video.filename or "").suffix.lower() != ".mp4":
        raise HTTPException(422, "Для кружка нужен квадратный MP4 (H.264), до 60 секунд")
    data = await video.read(MAX_VIDEO_NOTE_BYTES + 1)
    if len(data) > MAX_VIDEO_NOTE_BYTES:
        raise HTTPException(422, "Видео для кружка должно быть не больше 50 МБ")
    if not data:
        raise HTTPException(422, "Видеофайл пустой")
    with tempfile.TemporaryDirectory(prefix="broadcast-video-") as temp:
        path = Path(temp) / "video.mp4"
        await asyncio.to_thread(path.write_bytes, data)
        try:
            process = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_entries",
                "format=duration,format_name:stream=codec_type,codec_name,width,height,pix_fmt",
                "-of", "json", str(path),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise HTTPException(503, "Проверка видео недоступна: обновите контейнер админки") from None
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout=20)
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        try:
            metadata = json.loads(output) if process.returncode == 0 else {}
            streams = metadata.get("streams", [])
            videos = [s for s in streams if s.get("codec_type") == "video"]
            duration = float(metadata.get("format", {}).get("duration", 0))
            valid = (
                len(videos) == 1 and videos[0].get("width", 0) > 0
                and videos[0].get("width") == videos[0].get("height")
                and videos[0].get("codec_name") == "h264"
                and videos[0].get("pix_fmt") == "yuv420p"
                and "mp4" in metadata.get("format", {}).get("format_name", "").split(",")
                and math.isfinite(duration) and 0 < duration <= 60.001
                and all(s.get("codec_name") == "aac" for s in streams if s.get("codec_type") == "audio")
            )
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise HTTPException(422, "Нужен квадратный MP4: H.264, yuv420p, звук AAC или без звука, до 60 секунд. Экспортируйте его из Круг Студии.")
    return data, "video-note.mp4"


async def parse_video_note_input(message_type, video_note, image, send_tg, send_vk, text):
    if message_type not in ("message", "video_note"):
        raise HTTPException(422, "Неизвестный тип рассылки")
    if message_type == "message":
        if video_note is not None and video_note.filename:
            raise HTTPException(422, "Выберите тип рассылки «Кружок»")
        return None, None
    if not send_tg or send_vk:
        raise HTTPException(422, "Кружки доступны только для Telegram. Отключите ВК.")
    if image is not None and image.filename:
        raise HTTPException(422, "К кружку нельзя прикрепить изображение")
    if text.strip():
        raise HTTPException(422, "Кружок отправляется без текстовой подписи")
    if video_note is None or not video_note.filename:
        raise HTTPException(422, "Загрузите видео для кружка")
    try:
        return await validate_video_note(video_note)
    except asyncio.TimeoutError:
        raise HTTPException(422, "Не удалось проверить видео за 20 секунд. Экспортируйте MP4 заново.") from None
