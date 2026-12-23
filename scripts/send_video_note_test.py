"""Run inside the TG container; default is preview, --send sends to Разраб only."""

import argparse
import asyncio
from pathlib import Path

TAG = "Разраб"


async def main():
    parser = argparse.ArgumentParser(description="Тест кружка: только Telegram, тег Разраб")
    parser.add_argument("video", type=Path)
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    if not args.video.is_file():
        parser.error("Видеофайл не найден внутри контейнера")

    import asyncpg
    from aiogram import Bot
    from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
    from aiogram.types import FSInputFile
    from config import DATABASE_URL, TOKEN

    if not TOKEN or not DATABASE_URL:
        parser.error("В контейнере нужны BOT_TOKEN и DATABASE_URL")
    connection = await asyncpg.connect(DATABASE_URL, timeout=15)
    try:
        rows = await connection.fetch(
            """SELECT DISTINCT u.chat_id FROM tg_users u
               JOIN tags t ON t.id = u.tag_id
               WHERE t.name = $1 AND u.chat_id > 0
                 AND COALESCE(u.is_blocked, FALSE) = FALSE
               ORDER BY u.chat_id""", TAG
        )
    finally:
        await connection.close()

    print(f"Telegram, точный тег «{TAG}»: {len(rows)} получателей.", flush=True)
    if not rows:
        raise SystemExit("Нет активных получателей. Проверь тег в админке.")
    if len(rows) > 10:
        raise SystemExit("Тест остановлен: больше 10 получателей. Проверь тег.")
    if not args.send:
        print("Ничего не отправлено. Для тестовой отправки добавь --send.")
        return

    bot = Bot(TOKEN)
    file_id = None
    delivered = failed = 0
    try:
        for row in rows:
            try:
                for attempt in range(2):
                    try:
                        message = await bot.send_video_note(
                            chat_id=row["chat_id"],
                            video_note=file_id or FSInputFile(args.video),
                            request_timeout=300,
                        )
                        if message.video_note is None:
                            raise RuntimeError("Telegram не вернул video_note")
                        file_id = message.video_note.file_id
                        break
                    except TelegramRetryAfter as exc:
                        if attempt or exc.retry_after > 60:
                            raise
                        await asyncio.sleep(exc.retry_after + 1)
                delivered += 1
                print(f"Кружок доставлен: {delivered}.", flush=True)
            except TelegramAPIError as exc:
                failed += 1
                reason = exc.message.replace(TOKEN, "[скрыто]")
                print(f"Ошибка Telegram: {reason}", flush=True)
            except Exception as exc:
                failed += 1
                print(f"Сбой {type(exc).__name__}; автоматического повтора нет.", flush=True)
            await asyncio.sleep(0.1)
    finally:
        await bot.session.close()
    print(f"Итог: доставлено {delivered}, ошибок {failed}. Общая рассылка не запускалась.")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
