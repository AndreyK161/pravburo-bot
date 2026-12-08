import json
import unittest
from unittest.mock import patch
from urllib.error import URLError

from marketing_links import parse_marketing_start, resolve_marketing_start


class MarketingLinksTests(unittest.IsolatedAsyncioTestCase):
    async def test_targeted_link_keeps_all_tags_and_destination(self):
        metadata = {
            "utm_source": "vk", "utm_medium": "cpc", "utm_campaign": "campaign",
            "utm_content": "creative", "utm_term": "keyword", "bot_block": "referral",
        }
        with patch("marketing_links.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(metadata).encode()
            self.assertEqual(await resolve_marketing_start("blockref_42"), metadata)
            normal = await resolve_marketing_start("startref_42")
            self.assertNotIn("bot_block", normal)
            self.assertEqual(normal["utm_term"], "keyword")

    async def test_readable_selected_destinations_keep_campaign_position(self):
        for block in ("collectorspack", "consultation", "referral", "bailiffspack", "mfcpack", "lawyerchecklist", "microloans"):
            for suffix in ("", "_creative_keyword", "__keyword"):
                payload = f"{block}_vk_social_anticollektor{suffix}"
                with self.subTest(payload=payload), patch("marketing_links.urlopen") as request:
                    metadata = await resolve_marketing_start(payload)
                    self.assertEqual(metadata["bot_block"], block)
                    self.assertEqual(metadata["utm_source"], "vk")
                    self.assertEqual(metadata["utm_medium"], "social")
                    self.assertEqual(metadata["utm_campaign"], "anticollektor")
                    self.assertEqual(metadata["utm_term"], "keyword" if suffix else "")
                    request.assert_not_called()
        self.assertIsNone(parse_marketing_start("collectorspack_vk_legacycampaign"))

    async def test_unknown_destination_is_ignored(self):
        metadata = {
            "utm_source": "vk", "utm_medium": "cpc", "utm_campaign": "campaign",
            "utm_content": "", "utm_term": "", "bot_block": "unknown",
        }
        with patch("marketing_links.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(metadata).encode()
            self.assertNotIn("bot_block", await resolve_marketing_start("blockref_42"))

    async def test_source_medium_campaign_and_optional_tags(self):
        for payload, content, term in (
            ("start_tiktok-old_organic_moderation", "", ""),
            ("start_youtube_social_video_clip_keyword", "clip", "keyword"),
            ("start_youtube_social_video__keyword", "", "keyword"),
        ):
            with self.subTest(payload=payload):
                parsed = await resolve_marketing_start(payload)
                self.assertEqual(parsed["utm_source"], payload.split("_")[1])
                self.assertEqual(parsed["utm_medium"], payload.split("_")[2])
                self.assertEqual(parsed["utm_campaign"], payload.split("_")[3])
                self.assertEqual(parsed["utm_content"], content)
                self.assertEqual(parsed["utm_term"], term)

    async def test_unmarked_and_legacy_links_are_not_interpreted_as_marketing_start(self):
        for payload in (None, "start", "YDX-DIRECT", "banki_vk_campaign", "startref_bad", "start_vk"):
            self.assertIsNone(await resolve_marketing_start(payload))

    async def test_long_tags_are_loaded_by_reference(self):
        metadata = {
            "utm_source": "a" * 100, "utm_medium": "organic",
            "utm_campaign": "b" * 100, "utm_content": "clip", "utm_term": "",
        }
        with patch("marketing_links.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(metadata).encode()
            self.assertEqual(await resolve_marketing_start("startref_42"), metadata)
            request.assert_called_once_with("https://prav-buro.ru/go/bot-metadata/42", timeout=5)

    async def test_failed_or_invalid_lookup_falls_back_to_original_source(self):
        with patch("marketing_links.urlopen", side_effect=URLError("offline")):
            with self.assertLogs("marketing_links", level="WARNING"):
                self.assertIsNone(await resolve_marketing_start("startref_42"))
        with patch("marketing_links.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = b'{"utm_source":42}'
            with self.assertLogs("marketing_links", level="WARNING"):
                self.assertIsNone(await resolve_marketing_start("startref_42"))


if __name__ == "__main__":
    unittest.main()
