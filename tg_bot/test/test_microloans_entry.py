import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendDocument

import scenario_engine as engine
from handlers import parse_deeplink


class MicroloansEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_instagram_entry_sends_pdf_then_video_then_schedules_next_day(self):
        self.assertEqual(
            parse_deeplink("microloans_instagram"),
            ("advertising_microloans_materials", "instagram", None),
        )
        events = []
        bot = AsyncMock()

        async def send_pdf(*args, **kwargs):
            events.append("pdf")
            self.assertEqual(args[1].filename, "Защита от микрозаймов.pdf")

        async def send_message(*args, **kwargs):
            events.append("video")
            self.assertIn("https://youtu.be/yDWNN3j6N8Y", args[1])
            self.assertTrue(args[1].startswith("Если у вас есть микрозайм"))

        async def schedule(*args):
            events.append("schedule")
            self.assertEqual(args[:3], (7, 8, "welcome"))
            self.assertTrue(args[-1])

        bot.send_document.side_effect = send_pdf
        bot.send_message.side_effect = send_message
        earliest = datetime.now(timezone.utc) + timedelta(days=1)
        with (
            patch.object(engine, "update_current_stage", AsyncMock()),
            patch.object(engine, "set_blocked", AsyncMock()),
            patch.object(engine, "schedule_step", AsyncMock(side_effect=schedule)) as step,
            patch.dict(engine.LAST_BOT_MESSAGE, {}, clear=True),
        ):
            await engine.render_block(bot, 8, 7, "advertising_microloans_materials", replace=False)
        self.assertEqual(events, ["pdf", "video", "schedule"])
        self.assertGreaterEqual(step.call_args.args[3], earliest)
        self.assertLessEqual(step.call_args.args[3], datetime.now(timezone.utc) + timedelta(days=1))

    async def test_failed_pdf_delivery_does_not_send_video_or_schedule_funnel(self):
        bot = AsyncMock()
        bot.send_document.side_effect = TelegramNetworkError(
            method=SendDocument(chat_id=8, document="test"), message="timeout"
        )
        with (
            patch.object(engine, "update_current_stage", AsyncMock()),
            patch.object(engine, "set_blocked", AsyncMock()),
            patch.object(engine, "schedule_step", AsyncMock()) as step,
            patch.dict(engine.LAST_BOT_MESSAGE, {}, clear=True),
            self.assertLogs(engine.logger, level="WARNING"),
        ):
            await engine.render_block(bot, 8, 7, "advertising_microloans_materials", replace=False)
        step.assert_not_awaited()
        bot.send_message.assert_awaited_once()
        self.assertIn("Повторить отправку", str(bot.send_message.call_args.kwargs["reply_markup"]))


if __name__ == "__main__":
    unittest.main()
