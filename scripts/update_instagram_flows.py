"""Install Telegram flows used by the existing BotHelp links."""
import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from update_lawyerchecklist_quiz import OFFER_TEXT, OPTIONS

ROOT = Path(__file__).resolve().parents[1]
FLOWS = {'flow127': 1, 'plus': 2, 'arest': 3, 'vki': 4,
         'stas127': 5, 'stasplus': 6, 'stasarest': 7, 'stasvki': 8}


def update(path):
    original = path.read_text(encoding='utf-8')
    scenario = json.loads(original)
    blocks = scenario['blocks']
    template = blocks['advertising_consultation_checklist']
    # The standard successful consultation cancels reminders targeting welcome.
    # Keep this funnel's promised warmup independently addressable.
    blocks['instagram_main_entry'] = copy.deepcopy(blocks['welcome'])
    blocks['instagram_main_entry']['name'] = 'Instagram: начало основной цепочки'
    blocks['instagram_main_delay'] = {
        'type': 'delay', 'seconds': 259200, 'always': True,
        'next': 'instagram_main_entry', 'name': 'Instagram: прогрев через 3 дня',
    }
    for key, campaign_id in FLOWS.items():
        entry, question, offer, contact = [f'instagram_{key}_{suffix}' for suffix in ('materials', 'debt', 'offer', 'contact')]
        material = copy.deepcopy(template)
        material.update(name=f'Instagram: {key} — памятка', buttons=[], auto_next=[question, 'instagram_main_delay'], auto_next_delay=0)
        if key in ('vki', 'stasvki'):
            material['text'] = 'Вот памятка «10 вопросов, которые стоит задать юристу». Сохраните её перед консультацией по кредитной истории.'
        blocks[entry] = material
        options = OPTIONS + (['Сейчас долгов нет'] if key in ('vki', 'stasvki') else [])
        blocks[question] = {'type': 'message', 'text': 'Какая у вас примерно общая сумма долга?',
            'name': f'Instagram: {key} — сумма долга',
            'buttons': [{'text': text, 'quiz_question': question, 'quiz_score': score, 'next': offer}
                        for score, text in enumerate(options, 1)]}
        blocks[offer] = {'type': 'message', 'text': OFFER_TEXT, 'name': f'Instagram: {key} — разбор',
            'buttons': [{'text': 'Записаться на бесплатный разбор', 'next': contact}]}
        phone = copy.deepcopy(blocks['consultation_add_phone'])
        phone.update(name=f'Instagram: {key} — контакт', lead_campaign_id=campaign_id)
        blocks[contact] = phone
    blocks['advertising_children_materials'] = {
        'type': 'document', 'file': 'Запрет на списания детского пособия Правбюро.pdf',
        'send_as_document': True, 'text': 'Ваш шаблон заявления для защиты детского пособия. Сохраните документ, чтобы он был под рукой.',
        'buttons': [], 'auto_next': 'advertising_mfc_main_delay', 'auto_next_delay': 0,
        'name': 'Реклама: детские пособия',
    }
    if json.loads(original) == scenario:
        print('Связки уже установлены.')
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = path.with_name(f'scenario_before_instagram_flows_{stamp}.json')
    backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.instagram.tmp')
    temporary.write_text(json.dumps(scenario, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temporary.replace(path)
    print(f'Обновлено: {path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', nargs='?', type=Path, default=ROOT/'data/scenario.json')
    update(parser.parse_args().scenario)
