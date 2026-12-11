import unittest
from datetime import datetime, timezone
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import handlers


class ConsultationMenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_button_exits_pending_input_and_opens_consultation(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=7),
            chat=SimpleNamespace(id=8),
        )
        handlers.AWAITING_INPUT[7] = {"save_as": "phone", "next": "other"}
        bot = AsyncMock()
        with (
            patch("handlers.mark_active", new_callable=AsyncMock),
            patch("handlers.gate_next_block", new_callable=AsyncMock, return_value="consent") as gate,
            patch("handlers.render_block", new_callable=AsyncMock) as render,
        ):
            await handlers.consultation_menu_handler(message, bot)
        self.assertNotIn(7, handlers.AWAITING_INPUT)
        gate.assert_awaited_once_with(bot, 7, "consultation")
        render.assert_awaited_once_with(bot, 8, 7, "consent", replace=False)

    async def test_marketing_destinations_and_permanent_keyboard(self):
        message = SimpleNamespace(
            message_id=42, date=datetime.now(timezone.utc),
            from_user=SimpleNamespace(id=7, username="tester"),
            chat=SimpleNamespace(id=8),
        )
        for key in ("consultation", "referral", "bailiffspack", "collectorspack", "mfcpack", "lawyerchecklist", "microloans"):
            with self.subTest(key=key), ExitStack() as stack:
                mocks = {
                    name: stack.enter_context(patch(f"handlers.{name}", new_callable=AsyncMock))
                    for name in (
                        "mark_active", "upsert_user", "set_tag_by_name_if_untagged",
                        "cancel_user_steps", "save_quiz_answer", "gate_next_block",
                        "render_block", "resolve_marketing_start",
                    )
                }
                mocks["resolve_marketing_start"].return_value = {
                    "utm_source": "site", "utm_medium": "cpc",
                    "utm_campaign": "campaign", "utm_content": "creative", "utm_term": "",
                    "bot_block": key,
                }
                target = handlers.DEEPLINK_BLOCKS[key]
                mocks["gate_next_block"].return_value = target
                bot = AsyncMock()
                await handlers.command_start_handler(
                    message, bot, SimpleNamespace(args="blockref_42")
                )
                mocks["gate_next_block"].assert_awaited_once_with(bot, 7, target)
                mocks["render_block"].assert_awaited_once_with(bot, 8, 7, target, replace=False)
                markup = bot.send_message.call_args.kwargs["reply_markup"]
                self.assertTrue(markup.is_persistent)
                self.assertEqual(markup.keyboard[0][0].text, "Записаться на консультацию")
                source = mocks["upsert_user"].call_args.args[3]
                self.assertIn('"utm_content":"creative"', source)
                event = mocks["upsert_user"].call_args.kwargs["start_event"]
                self.assertEqual(event["raw_payload"], "blockref_42")
                self.assertEqual(event["message_id"], message.message_id)
                self.assertEqual(event["attribution"]["bot_block"], key)


if __name__ == "__main__":
    unittest.main()
