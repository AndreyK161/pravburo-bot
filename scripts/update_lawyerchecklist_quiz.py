"""Add debt question after lawyerchecklist materials, preserving other branches."""
import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTION = 'lawyerchecklist_debt'
OFFER = 'lawyerchecklist_offer'
CONTACT = 'lawyerchecklist_contact'
OPTIONS = [
    '200 000 ₽ или меньше',
    'Свыше 200 000 ₽ до 500 000 ₽',
    'Свыше 500 000 ₽ до 1 млн ₽',
    'Более 1 млн ₽',
]
OFFER_TEXT = '''Спасибо за ответ! На бесплатном разборе юрист Правбюро разберётся в вашей ситуации с долгами и кредитами. Проверим, можно ли снизить ежемесячные платежи или законно списать долги. Если счета арестовали или с карт списывают деньги, подскажем, что можно сделать.

Оставьте имя и номер телефона — мы свяжемся с вами и договоримся о времени консультации.'''


def update(path):
    original = path.read_text(encoding='utf-8')
    scenario = json.loads(original)
    blocks = scenario['blocks']
    materials = blocks['advertising_consultation_checklist']
    # The standard phone input sends the lead through consultation_contact.
    contact = copy.deepcopy(blocks['consultation_add_phone'])
    contact['name'] = 'Чек-лист юриста: имя и телефон'
    blocks[CONTACT] = contact
    blocks[QUESTION] = {
        'type': 'message', 'text': 'Какая у вас примерно общая сумма долга?',
        'buttons': [{'text': text, 'quiz_question': QUESTION, 'quiz_score': index,
                     'next': OFFER} for index, text in enumerate(OPTIONS, 1)],
        'name': 'Чек-лист юриста: сумма долга',
    }
    blocks[OFFER] = {
        'type': 'message', 'text': OFFER_TEXT,
        'buttons': [{'text': 'Записаться на бесплатный разбор', 'next': CONTACT}],
        'name': 'Чек-лист юриста: бесплатный разбор',
    }
    materials['auto_next'] = QUESTION
    materials['auto_next_delay'] = 0
    if json.loads(original) == scenario:
        print('Мини-квиз уже установлен.')
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = path.with_name(f'scenario_before_lawyerchecklist_{stamp}.json')
    backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.lawyerchecklist.tmp')
    temporary.write_text(json.dumps(scenario, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)
    print(f'Обновлено: {path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', nargs='?', type=Path, default=ROOT / 'data/scenario.json')
    update(parser.parse_args().scenario)
