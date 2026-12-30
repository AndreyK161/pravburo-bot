import io
import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, UploadFile

import broadcast_video
from routes import routes_broadcast as broadcast
from test_broadcast_buttons import database_pool


class VideoBroadcastTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_geometry_rotation_and_duration(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg and ffprobe required")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "original.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=192x108:d=1.2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
            ], check=True)
            source = path.read_bytes()
            data, _ = await broadcast_video.validate_video_note(
                UploadFile(io.BytesIO(source), filename="original.mp4"), round_video=False,
            )
            self.assertEqual(data, source)
            self.assertEqual(
                await broadcast_video.probe_video(data, round_video=False),
                {"width": 192, "height": 108, "duration": 2},
            )
            rotated = Path(directory) / "rotated.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(path),
                "-c", "copy", str(rotated),
            ], check=True)
            self.assertEqual(
                await broadcast_video.probe_video(rotated.read_bytes(), round_video=False),
                {"width": 108, "height": 192, "duration": 2},
            )

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.valid = None
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            path = Path(cls.temp.name) / "square.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=0.2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
            ], check=True)
            cls.valid = path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    async def test_real_mp4_accepted_and_corrupt_file_rejected(self):
        if self.valid is None:
            self.skipTest("ffmpeg/ffprobe unavailable")
        data, filename = await broadcast_video.validate_video_note(UploadFile(io.BytesIO(self.valid), filename="square.mp4"))
        self.assertEqual(data, self.valid)
        self.assertEqual(filename, "video-note.mp4")
        with self.assertRaises(HTTPException):
            await broadcast_video.validate_video_note(UploadFile(io.BytesIO(b"not a video"), filename="fake.mp4"))

    async def test_oversize_upload_read_is_bounded(self):
        upload = SimpleNamespace(filename="big.mp4", read=AsyncMock(return_value=b"123456"))
        with patch.object(broadcast_video, "MAX_VIDEO_NOTE_BYTES", 5), self.assertRaises(HTTPException):
            await broadcast_video.validate_video_note(upload)
        upload.read.assert_awaited_once_with(6)

    async def test_rejects_bad_dimensions_codec_duration_and_sound(self):
        good = {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 640, "height": 640, "pix_fmt": "yuv420p"}], "format": {"duration": "60", "format_name": "mov,mp4"}}
        variants = []
        for field, value in [("width", 1280), ("codec_name", "hevc"), ("pix_fmt", "yuv444p")]:
            metadata = json.loads(json.dumps(good))
            metadata["streams"][0][field] = value
            variants.append(metadata)
        for duration in ("61", "nan", "0"):
            metadata = json.loads(json.dumps(good))
            metadata["format"]["duration"] = duration
            variants.append(metadata)
        metadata = json.loads(json.dumps(good))
        metadata["streams"].append({"codec_type": "audio", "codec_name": "pcm_s16le"})
        variants.append(metadata)
        for metadata in variants:
            with self.subTest(metadata=metadata):
                process = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(json.dumps(metadata).encode(), None)))
                with patch.object(broadcast_video.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)), self.assertRaises(HTTPException):
                    await broadcast_video.validate_video_note(UploadFile(io.BytesIO(b"fake"), filename="video.mp4"))

    async def test_mode_validation_rejects_vk_photo_text_and_missing_video(self):
        video = SimpleNamespace(filename="circle.mp4")
        for args in [
            ("video_note", video, None, True, True, ""),
            ("video_note", video, None, False, False, ""),
            ("video_note", video, video, True, False, ""),
            ("video_note", video, None, True, False, "caption"),
            ("video_note", None, None, True, False, ""),
            ("message", video, None, True, False, "text"),
            ("invalid", None, None, True, False, "text"),
        ]:
            with self.subTest(args=args), self.assertRaises(HTTPException):
                await broadcast_video.parse_video_note_input(*args)

    async def test_delivery_is_video_note_with_cached_id_and_buttons(self):
        bot = AsyncMock()
        bot.send_video_note.return_value = SimpleNamespace(video_note=SimpleNamespace(file_id="cached-note"))
        progress, done = AsyncMock(), AsyncMock()
        with patch.object(broadcast.bot_client, "bot", bot), patch.object(broadcast, "BROADCAST_RATE_PER_SECOND", 10000):
            await broadcast._run_broadcast(
                [("tg", 1, 11), ("tg", 2, 22), ("tg", 3, 33)], "", None, None,
                progress, done, video_note_bytes=b"video", video_note_filename="note.mp4",
                buttons=[{"text": "Ссылка", "url": "https://example.com"}],
            )
        calls = bot.send_video_note.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].kwargs["video_note"].data, b"video")
        self.assertTrue(all(c.kwargs["video_note"] == "cached-note" for c in calls[1:]))
        self.assertEqual(calls[0].kwargs["reply_markup"].inline_keyboard[0][0].text, "Ссылка")
        bot.send_message.assert_not_called()
        bot.send_photo.assert_not_called()
        progress.assert_awaited_with(3, 0, 0)
        done.assert_awaited_once()

    async def test_schedule_stores_video_and_restores_it_for_delivery(self):
        conn = AsyncMock()
        video = SimpleNamespace(filename="circle.mp4")
        with patch.object(broadcast.database, "DB_POOL", database_pool(conn)), patch.object(broadcast_video, "validate_video_note", AsyncMock(return_value=(b"video", "video-note.mp4"))):
            await broadcast.schedule_broadcast(
                text="", tag_id="7", send_tg=True, send_vk=False, image=None, buttons="[]",
                scheduled_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                message_type="video_note", video_note=video,
            )
        self.assertEqual(conn.execute.call_args.args[-3:], (b"video", "video-note.mp4", True))
        conn.fetchrow.return_value = dict(text="", tag_id=7, send_tg=True, send_vk=False, image_bytes=None, image_filename=None, buttons="[]", video_note_bytes=b"video", video_note_filename="video-note.mp4")
        with patch.object(broadcast.database, "DB_POOL", database_pool(conn)), patch.object(broadcast, "_fetch_recipients", AsyncMock(return_value=[("tg", 1, 11)])), patch.object(broadcast, "_run_broadcast", AsyncMock()) as run:
            await broadcast._send_scheduled_broadcast("id")
        self.assertEqual(run.call_args.kwargs["video_note_bytes"], b"video")

    async def test_regular_video_accepts_wide_long_media_but_round_mode_rejects_it(self):
        metadata = {'streams': [{'codec_type':'video','codec_name':'h264','width':1280,'height':720,'pix_fmt':'yuv420p'}], 'format':{'duration':'120','format_name':'mov,mp4'}}
        process = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(json.dumps(metadata).encode(), None)))
        with patch.object(broadcast_video.asyncio, 'create_subprocess_exec', AsyncMock(return_value=process)):
            data, filename = await broadcast_video.validate_video_note(UploadFile(io.BytesIO(b'video'), filename='wide.mp4'), round_video=False)
            self.assertEqual((data,filename),(b'video','video.mp4'))
            with self.assertRaises(HTTPException):
                await broadcast_video.validate_video_note(UploadFile(io.BytesIO(b'video'), filename='wide.mp4'))

    async def test_regular_video_delivery_keeps_caption_buttons_and_cached_file(self):
        bot=AsyncMock()
        bot.send_video.return_value=SimpleNamespace(video=SimpleNamespace(file_id='cached-video'))
        info = {"width": 1920, "height": 1080, "duration": 32}
        with patch.object(broadcast.bot_client,'bot',bot), patch.object(broadcast,'BROADCAST_RATE_PER_SECOND',10000), patch.object(broadcast, "probe_video", AsyncMock(return_value=info)):
            await broadcast._run_broadcast([('tg',1,11),('tg',2,22)],'<b>Подпись</b>',None,None,AsyncMock(),AsyncMock(),video_note_bytes=b'video',video_note_filename='video.mp4',video_is_round=False,buttons=[{'text':'Ссылка','url':'https://example.com'}])
        self.assertEqual(bot.send_video.await_count,2)
        first,last=bot.send_video.call_args_list
        self.assertEqual(first.kwargs['video'].data,b'video')
        self.assertEqual(last.kwargs['video'],'cached-video')
        for call in bot.send_video.call_args_list:
            self.assertEqual({key: call.kwargs[key] for key in info}, info)
        self.assertEqual(last.kwargs['caption'],'<b>Подпись</b>')
        self.assertTrue(last.kwargs['supports_streaming'])
        self.assertEqual(last.kwargs['reply_markup'].inline_keyboard[0][0].text,'Ссылка')
        bot.send_video_note.assert_not_called()
        bot.send_photo.assert_not_called()

    async def test_regular_video_schedule_stores_type_and_caption_limit(self):
        conn=AsyncMock()
        with patch.object(broadcast.database,'DB_POOL',database_pool(conn)), patch.object(broadcast_video,'validate_video_note',AsyncMock(return_value=(b'video','video.mp4'))):
            await broadcast.schedule_broadcast(text='Подпись',tag_id='',send_tg=True,send_vk=False,image=None,buttons='[]',scheduled_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),message_type='video',video_note=SimpleNamespace(filename='video.mp4'))
            self.assertEqual(conn.execute.call_args.args[-3:],(b'video','video.mp4',False))
            with self.assertRaises(HTTPException):
                await broadcast.start_broadcast(text='x'*1025,tag_id='',send_tg=True,send_vk=False,image=None,buttons='[]',message_type='video',video_note=SimpleNamespace(filename='video.mp4'))
