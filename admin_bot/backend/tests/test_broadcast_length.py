import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from routes import routes_broadcast as broadcast


class BroadcastLengthTests(unittest.IsolatedAsyncioTestCase):
    def image(self):
        return SimpleNamespace(filename="photo.jpg", content_type="image/jpeg", read=AsyncMock(return_value=b"photo"))

    def test_decoded_text_is_counted_without_tags_or_link_attributes(self):
        examples = [
            ("<b>Жирный</b> <u>текст</u>", "Жирный текст"),
            ('<blockquote>А &amp; Б\n<i>Цитата</i></blockquote>', "А & Б\nЦитата"),
            ('<a href="https://example.com/?a=1&amp;b=2">Ссылка</a>', "Ссылка"),
            ("&lt;b&gt;текст&lt;/b&gt;", "<b>текст</b>"),
            ("&#128126;&#x1f539; 👇🏻 &nbsp;", "👾🔹 👇🏻 \xa0"),
        ]
        for source, visible in examples:
            with self.subTest(source=source):
                self.assertEqual(broadcast.telegram_text_length(source), len(visible))

    async def test_exact_limit_with_formatting_and_emoji_preserves_original_html(self):
        text = '<blockquote><b>' + 'я' * 1022 + ' 👾' + '</b></blockquote>'
        self.assertGreater(len(text), 1024)
        image = self.image()
        result = await broadcast._parse_broadcast_input(text, "", True, False, image)
        self.assertEqual(result[0], text)
        image.read.assert_awaited_once()
        # Exactly 1024 characters after decoding: formatting must not cause rejection.
        text = '<u>' + '&amp;' * 1024 + '</u>'
        result = await broadcast._parse_broadcast_input(text, "", True, False, self.image())
        self.assertEqual(result[0], text)

    async def test_over_limit_reports_visible_length_before_reading_image(self):
        image = self.image()
        with self.assertRaises(HTTPException) as error:
            await broadcast._parse_broadcast_input('<b>' + 'я' * 1025 + '</b>', "", True, False, image)
        self.assertEqual(error.exception.status_code, 422)
        self.assertIn("сейчас 1025", error.exception.detail)
        image.read.assert_not_awaited()

    async def test_vk_only_and_text_without_image_are_not_subject_to_caption_limit(self):
        text = "я" * 1025
        for tg, vk, image in [(False, True, self.image()), (True, False, None)]:
            result = await broadcast._parse_broadcast_input(text, "", tg, vk, image)
            self.assertEqual(result[0], text)

    async def test_scheduling_uses_same_decoded_caption_validation(self):
        from datetime import datetime, timedelta, timezone
        from test_broadcast_buttons import database_pool
        conn = AsyncMock()
        text = '<blockquote>' + 'я' * 1024 + '</blockquote>'
        with patch.object(broadcast.database, "DB_POOL", database_pool(conn)):
            await broadcast.schedule_broadcast(text=text, tag_id="", send_tg=True, send_vk=False,
                scheduled_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(), image=self.image(), buttons="[]")
        self.assertEqual(conn.execute.call_args.args[2], text)
