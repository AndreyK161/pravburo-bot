"""Unify material entries; preserve old callbacks, links and configured warmup delays."""
import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATERIALS = ['advertising_mfc_materials','advertising_collectors_materials',
 'advertising_consultation_checklist','advertising_bailiffs_materials',
 'advertising_payment_guide','advertising_children_materials','advertising_limitation_period']


def update(path):
    original = path.read_text(encoding='utf-8')
    scenario = json.loads(original)
    blocks = scenario['blocks']
    # Existing main content, one independent destination immune to consultation cancellation.
    blocks['instagram_main_entry'] = copy.deepcopy(blocks['welcome'])
    blocks['instagram_main_entry']['name'] = 'Основная прогревающая воронка: вход после материалов'
    blocks['instagram_main_delay'] = dict(type='delay', seconds=259200, always=True,
                                         next='instagram_main_entry', name='Материалы: основной прогрев через 3 дня')
    for block in blocks.values():
        if block.get('type') == 'delay' and block.get('next') == 'welcome' and any(block is blocks.get(k) for k in ('advertising_mfc_main_delay','advertising_microloans_main_delay')):
            block.update(next='instagram_main_entry', always=True)
    for key in MATERIALS:
        block = blocks.get(key)
        if not block:
            continue
        if key == 'advertising_consultation_checklist':
            block['auto_next'] = ['lawyerchecklist_debt', 'instagram_main_delay']
            question = blocks.get('lawyerchecklist_debt', {})
            options = question.get('buttons', [])
            if options and not any(b.get('text') == 'Сейчас долгов нет' for b in options):
                extra = copy.deepcopy(options[-1])
                extra.update(text='Сейчас долгов нет', quiz_score=5, quiz_question='lawyerchecklist_debt')
                options.append(extra)
            blocks['lawyerchecklist_contact']['inherit_entry_campaign'] = True
            blocks['lawyerchecklist_contact'].pop('lead_campaign_id', None)
            continue
        existing = block.get('auto_next')
        targets = existing if isinstance(existing, list) else [existing] if existing else []
        targets = ['instagram_main_entry' if t == 'welcome' else t for t in targets]
        if 'consultation' not in targets:
            targets.insert(0, 'consultation')
        block.update(auto_next=targets, auto_next_delay=0)
    video = blocks.get('advertising_microloans_video')
    if video:
        targets = video.get('auto_next')
        targets = targets if isinstance(targets, list) else [targets] if targets else []
        if 'consultation' not in targets:
            video['auto_next'] = ['consultation', *targets]
    for key, block in blocks.items():
        if key.startswith('instagram_') and key not in ('instagram_main_entry', 'instagram_main_delay'):
            block['legacy_entry'] = True
    if json.loads(original) == scenario:
        print('Общие входы уже настроены.'); return
    backup = path.with_name('scenario_before_unified_entries_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.json')
    backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.unified.tmp')
    temporary.write_text(json.dumps(scenario, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temporary.replace(path)
    print(f'Обновлено: {path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('scenario', nargs='?', type=Path, default=ROOT/'data/scenario.json')
    update(p.parse_args().scenario)
