import json
from pathlib import Path
import sys
import tempfile
import unittest

from handlers import parse_deeplink
from entry_campaign import entry_campaign
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from unify_material_entries import update


class UnifiedEntryTests(unittest.TestCase):
    def test_legacy_accounts_open_same_material_but_keep_their_label(self):
        for pb, stas, number in [('flow127','stas127',1),('plus','stasplus',2),('arest','stasarest',3),('vki','stasvki',4)]:
            self.assertEqual(parse_deeplink(pb+'_instagram_organic_test')[0], 'advertising_consultation_checklist')
            self.assertEqual(parse_deeplink(stas+'_instagram-stas_organic_test')[0], 'advertising_consultation_checklist')
            self.assertEqual(entry_campaign(pb), number)
            self.assertEqual(entry_campaign(stas), number+4)
        self.assertEqual(parse_deeplink('stassrok_instagram-stas_organic_srok')[0], parse_deeplink('srok_youtube_organic_srok')[0])

    def test_new_canonical_links_use_attribution_and_do_not_leak_previous_label(self):
        self.assertEqual(entry_campaign('click_example',dict(bot_block='lawyerchecklist',utm_source='instagram-stas',utm_campaign='vki')),8)
        self.assertEqual(entry_campaign('lawyerchecklist_instagram-pb_organic_127'),1)
        self.assertEqual(entry_campaign('click_example',dict(bot_block='lawyerchecklist',utm_source='youtube',utm_campaign='127')),0)
        self.assertEqual(entry_campaign(None),0)

    def test_installer_preserves_delays_callbacks_custom_content_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'scenario.json'
            blocks={'welcome':{'type':'message','text':'existing main'},'custom':{'text':'keep'},
              'lawyerchecklist_contact':{'type':'input','save_as':'phone'},
              'advertising_consultation_checklist':{'type':'document','file':'memo.pdf'},
              'advertising_mfc_main_delay':{'type':'delay','seconds':259200,'next':'welcome'},
              'advertising_collectors_materials':{'auto_next':'advertising_mfc_main_delay'},
              'instagram_stasvki_contact':{'lead_campaign_id':8},
              'advertising_limitation_period':{'auto_next':'welcome'}}
            path.write_text(json.dumps({'blocks':blocks}))
            update(path); after=json.loads(path.read_text())['blocks']
            self.assertEqual(after['custom'],blocks['custom'])
            self.assertEqual(after['instagram_stasvki_contact']['lead_campaign_id'],8)
            self.assertEqual(after['advertising_mfc_main_delay']['seconds'],259200)
            self.assertEqual(after['advertising_mfc_main_delay']['next'],'instagram_main_entry')
            self.assertTrue(after['lawyerchecklist_contact']['inherit_entry_campaign'])
            self.assertIn('consultation',after['advertising_limitation_period']['auto_next'])
            update(path);self.assertEqual(len(list(Path(temp).glob('scenario_before*'))),1)
