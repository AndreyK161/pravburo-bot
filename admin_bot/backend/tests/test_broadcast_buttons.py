import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from routes import routes_broadcast as broadcast


BUTTONS = [{"text": "❗️Скачать антиколлекторский набор", "url": "https://prav-buro.ru/go?source=gl5rcbw"}]


def database_pool(conn):
    context = AsyncMock()
    context.__aenter__.return_value = conn
    pool = MagicMock()
    pool.acquire.return_value = context
    return pool


class BroadcastButtonTests(unittest.IsolatedAsyncioTestCase):
    def test_buttons_validate_before_sending(self):
        self.assertEqual(broadcast._parse_broadcast_buttons(json.dumps(BUTTONS)), BUTTONS)
        self.assertEqual(broadcast._parse_broadcast_buttons("[]"), [])
        for value in ("bad json", "{}", '[{"text":"Missing URL"}]', '[{"text":"Bad","url":"javascript:alert(1)"}]'):
            with self.subTest(value=value), self.assertRaises(HTTPException):
                broadcast._parse_broadcast_buttons(value)

    async def test_telegram_button_is_attached_to_photo_and_text(self):
        for image in (None, b"photo"):
            with self.subTest(image=image):
                bot = AsyncMock()
                bot.send_photo.return_value = SimpleNamespace(photo=[SimpleNamespace(file_id="cached-photo")])
                progress, done = AsyncMock(), AsyncMock()
                with patch.object(broadcast.bot_client, "bot", bot):
                    await broadcast._run_broadcast(
                        [("tg", 7, 8)], "<b>Текст</b>", image, "photo.jpg",
                        progress, done, buttons=BUTTONS,
                    )
                call = bot.send_photo.call_args if image else bot.send_message.call_args
                button = call.kwargs["reply_markup"].inline_keyboard[0][0]
                self.assertEqual(button.text, BUTTONS[0]["text"])
                self.assertEqual(button.url, BUTTONS[0]["url"])
                progress.assert_awaited_once_with(1, 0, 0)
                done.assert_awaited_once()

    async def test_vk_uses_link_button(self):
        api = SimpleNamespace(messages=SimpleNamespace(send=AsyncMock()))
        with patch.object(broadcast.bot_client, "vk_api", api):
            await broadcast._run_broadcast(
                [("vk", 7, 8)], "Текст", None, None, AsyncMock(), AsyncMock(), buttons=BUTTONS,
            )
        action = json.loads(api.messages.send.call_args.kwargs["keyboard"])["buttons"][0][0]["action"]
        self.assertEqual(action["type"], "open_link")
        self.assertEqual(action["link"], BUTTONS[0]["url"])
        self.assertEqual(action["label"], BUTTONS[0]["text"])

    async def test_vk_failure_reports_reason_without_request_secrets(self):
        error = broadcast.VKAPIError[100](
            error_msg="Invalid keyboard https://example.com/test test-secret",
            request_params=[{"key": "access_token", "value": "test-secret"}],
        )
        api = SimpleNamespace(messages=SimpleNamespace(send=AsyncMock(side_effect=error)))
        errors, progress, done = [], AsyncMock(), AsyncMock()
        with (
            patch.object(broadcast.bot_client, "vk_api", api),
            patch("config.VK_TOKEN", "test-secret"),
            self.assertLogs(broadcast.logger, level="WARNING") as logs,
        ):
            await broadcast._run_broadcast(
                [("vk", 7, 8)], "Текст", None, None, progress, done, errors=errors,
            )
        progress.assert_awaited_once_with(0, 0, 1)
        done.assert_awaited_once()
        self.assertIn("код 100", errors[0])
        self.assertNotIn("test-secret", str(errors) + str(logs.output))
        self.assertNotIn("https://", str(errors) + str(logs.output))

    async def test_vk_photo_upload_uses_multipart_and_validates_photo_before_save(self):
        image = b"\x89PNG\r\n\x1a\n" + b"test-png"
        api = SimpleNamespace(
            request=AsyncMock(side_effect=[
                {"response": {"upload_url": "https://upload.example.com/photo"}},
                {"response": [{"owner_id": -12, "id": 34, "access_key": "key"}]},
            ]),
            http_client=SimpleNamespace(request_text=AsyncMock(return_value=json.dumps({
                "photo": "[{photo data}]", "server": 123, "hash": "hash", "ignored": "not forwarded",
            }))),
        )
        attachment = await broadcast._upload_vk_broadcast_photo(api, image, 8)
        self.assertEqual(attachment, "photo-12_34_key")
        payload = api.http_client.request_text.call_args.kwargs["data"]()
        part = payload._parts[0][0]
        self.assertEqual(part.headers["Content-Type"], "image/png")
        self.assertIn('name="photo"', part.headers["Content-Disposition"])
        self.assertIn('filename="broadcast.png"', part.headers["Content-Disposition"])
        self.assertEqual(part._value, image)
        method, params = api.request.call_args.args
        self.assertEqual(method, "photos.saveMessagesPhoto")
        self.assertEqual(set(params), {"photo", "server", "hash"})

    async def test_vk_rejected_upload_never_calls_save_photo(self):
        for response in ({"server": 1, "hash": "hash"}, {"photo": "[]", "server": 1, "hash": "hash"}):
            api = SimpleNamespace(
                request=AsyncMock(return_value={"response": {"upload_url": "https://upload.example.com/photo"}}),
                http_client=SimpleNamespace(request_text=AsyncMock(return_value=json.dumps(response))),
            )
            with self.assertRaises(broadcast.VKAPIError):
                await broadcast._upload_vk_broadcast_photo(api, b"\xff\xd8image", 8)
            api.request.assert_awaited_once()

    async def test_vk_broadcast_uploads_once_and_reuses_photo_attachment(self):
        api = SimpleNamespace(messages=SimpleNamespace(send=AsyncMock()))
        with (
            patch.object(broadcast.bot_client, "vk_api", api),
            patch.object(broadcast, "_upload_vk_broadcast_photo", AsyncMock(return_value="photo-12_34")) as upload,
        ):
            await broadcast._run_broadcast(
                [("vk", 7, 8), ("vk", 9, 10)], "Текст", b"photo", "photo.png", AsyncMock(), AsyncMock(),
            )
        upload.assert_awaited_once_with(api, b"photo", 8)
        self.assertEqual(api.messages.send.await_count, 2)
        self.assertTrue(all(call.kwargs["attachment"] == "photo-12_34" for call in api.messages.send.call_args_list))

    async def test_schedule_persists_buttons_image_and_time(self):
        conn = AsyncMock()
        image = SimpleNamespace(
            filename="photo.jpg", content_type="image/jpeg", read=AsyncMock(return_value=b"photo")
        )
        scheduled_at = datetime.now(timezone.utc) + timedelta(hours=1)
        with patch.object(broadcast.database, "DB_POOL", database_pool(conn)):
            await broadcast.schedule_broadcast(
                text="Текст", tag_id="", send_tg=True, send_vk=False,
                scheduled_at=scheduled_at.isoformat(), image=image, buttons=json.dumps(BUTTONS),
            )
        args = conn.execute.call_args.args
        self.assertIn("buttons", args[0])
        self.assertEqual(args[6], b"photo")
        self.assertEqual(args[8], scheduled_at)
        self.assertEqual(json.loads(args[9]), BUTTONS)

    async def test_scheduled_delivery_restores_buttons_and_handles_old_broadcasts(self):
        for stored in (json.dumps(BUTTONS), BUTTONS, "[]"):
            with self.subTest(stored=stored):
                conn = AsyncMock()
                conn.fetchrow.return_value = {
                    "text": "Текст", "tag_id": None, "send_tg": True, "send_vk": False,
                    "image_bytes": b"photo", "image_filename": "photo.jpg", "buttons": stored,
                    "video_note_bytes": None, "video_note_filename": None,
                }
                with (
                    patch.object(broadcast.database, "DB_POOL", database_pool(conn)),
                    patch.object(broadcast, "_fetch_recipients", AsyncMock(return_value=[("tg", 7, 8)])),
                    patch.object(broadcast, "_run_broadcast", AsyncMock()) as run,
                ):
                    await broadcast._send_scheduled_broadcast("test-id")
                expected = json.loads(stored) if isinstance(stored, str) else stored
                self.assertEqual(run.call_args.kwargs["buttons"], expected)


if __name__ == "__main__":
    unittest.main()
