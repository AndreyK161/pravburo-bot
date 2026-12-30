"""Validate uploaded video notes before starting or scheduling any delivery."""

import asyncio
import json
import math
import tempfile
from pathlib import Path

from fastapi import HTTPException, UploadFile

MAX_VIDEO_NOTE_BYTES = 50_000_000


async def validate_video_note(video: UploadFile, *, round_video: bool = True) -> tuple[bytes, str]:
    if Path(video.filename or "").suffix.lower() != ".mp4":
        raise HTTPException(422, "Загрузите MP4 (H.264)")
    data = await video.read(MAX_VIDEO_NOTE_BYTES + 1)
    if len(data) > MAX_VIDEO_NOTE_BYTES:
        raise HTTPException(422, "Видео должно быть не больше 50 МБ")
    if not data:
        raise HTTPException(422, "Видеофайл пустой")
    await probe_video(data, round_video=round_video)
    return data, "video-note.mp4" if round_video else "video.mp4"


async def probe_video(data: bytes, *, round_video: bool) -> dict[str, int]:
    with tempfile.TemporaryDirectory(prefix="broadcast-video-") as temp:
        path = Path(temp) / "video.mp4"
        await asyncio.to_thread(path.write_bytes, data)
        try:
            process = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-show_entries",
                "format=duration,format_name:stream=codec_type,codec_name,width,height,pix_fmt,sample_aspect_ratio:stream_side_data=rotation",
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
                and videos[0].get("height", 0) > 0
                and (not round_video or videos[0].get("width") == videos[0].get("height"))
                and videos[0].get("codec_name") == "h264"
                and videos[0].get("pix_fmt") == "yuv420p"
                and "mp4" in metadata.get("format", {}).get("format_name", "").split(",")
                and math.isfinite(duration) and duration > 0 and (not round_video or duration <= 60.001)
                and all(s.get("codec_name") == "aac" for s in streams if s.get("codec_type") == "audio")
            )
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise HTTPException(422, "Нужен MP4: H.264, yuv420p, звук AAC или без звука." + (" Для кружка — квадратный кадр и до 60 секунд." if round_video else ""))
    stream = videos[0]
    width, height = stream["width"], stream["height"]
    aspect = stream.get("sample_aspect_ratio", "1:1")
    if aspect not in ("N/A", "0:1"):
        numerator, denominator = map(int, aspect.split(":"))
        if numerator > 0 and denominator > 0:
            width = max(1, round(width * numerator / denominator))
    rotation = next((item["rotation"] for item in stream.get("side_data_list", []) if "rotation" in item), 0)
    if rotation % 180 == 90:
        width, height = height, width
    return {"width": width, "height": height, "duration": max(1, math.ceil(duration))}


async def parse_video_note_input(message_type, video_note, image, send_tg, send_vk, text):
    if message_type not in ("message", "video_note", "video"):
        raise HTTPException(422, "Неизвестный тип рассылки")
    if message_type == "message":
        if video_note is not None and video_note.filename:
            raise HTTPException(422, "Выберите тип рассылки «Кружок»")
        return None, None
    if not send_tg or send_vk:
        raise HTTPException(422, "Видео и кружки доступны только для Telegram. Отключите ВК.")
    if image is not None and image.filename:
        raise HTTPException(422, "К видео нельзя прикрепить отдельное изображение")
    if message_type == "video_note" and text.strip():
        raise HTTPException(422, "Кружок отправляется без текстовой подписи")
    if video_note is None or not video_note.filename:
        raise HTTPException(422, "Загрузите видео")
    try:
        return await validate_video_note(video_note) if message_type == "video_note" else await validate_video_note(video_note, round_video=False)
    except asyncio.TimeoutError:
        raise HTTPException(422, "Не удалось проверить видео за 20 секунд. Экспортируйте MP4 заново.") from None
