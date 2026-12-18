"""Install the payment guide advertising entry without replacing the live scenario."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]


def update(path):
    original = path.read_text(encoding='utf-8')
    scenario = json.loads(original)
    if 'welcome' not in scenario['blocks']:
        raise ValueError('Не найден вход в основную цепочку welcome')
    scenario['blocks']['advertising_payment_guide'] = {
        'type': 'document', 'file': 'payment_reduction_guide.pdf',
        'display_filename': '4 способа снизить платёж – Правбюро.pdf',
        'send_as_document': True,
        'text': 'Ваш материал «4 способа снизить платёж» от юристов Правбюро 👇\nСкачайте документ, чтобы он был под рукой.',
        'buttons': [], 'auto_next': 'welcome', 'auto_next_delay': 0,
        'name': 'Реклама: 4 способа снизить платёж',
    }
    media = path.parent / 'files' / 'payment_reduction_guide.pdf'
    media.parent.mkdir(parents=True, exist_ok=True)
    copyfile(ROOT / 'scripts/assets/payment_reduction_guide.pdf', media)
    if json.loads(original) == scenario:
        print('Блок уже установлен. PDF скопирован.')
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = path.with_name(f'scenario_before_payment_guide_{stamp}.json')
    backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.payment-guide.tmp')
    temporary.write_text(json.dumps(scenario, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temporary.replace(path)
    print(f'Обновлено: {path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', nargs='?', type=Path, default=ROOT/'data/scenario.json')
    update(parser.parse_args().scenario)
