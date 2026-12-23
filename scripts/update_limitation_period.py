"""Install the limitation period advertising entry without replacing the live scenario."""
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
    scenario['blocks']['advertising_limitation_period'] = {
        'type': 'document', 'file': 'limitation_period.pdf',
        'display_filename': 'Правбюро — Заявление о применении срока исковой давности.pdf',
        'send_as_document': True,
        'text': 'Ваш шаблон заявления о применении срока исковой давности от юристов Правбюро 👇\nСкачайте документ, чтобы он был под рукой.',
        'buttons': [], 'auto_next': 'welcome', 'auto_next_delay': 0,
        'name': 'Реклама: СРОК — заявление об исковой давности',
    }
    media = path.parent / 'files' / 'limitation_period.pdf'
    media.parent.mkdir(parents=True, exist_ok=True)
    copyfile(ROOT / 'scripts/assets/limitation_period.pdf', media)
    if json.loads(original) == scenario:
        print('Блок уже установлен. PDF скопирован.')
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = path.with_name(f'scenario_before_limitation_period_{stamp}.json')
    backup.write_text(original, encoding='utf-8')
    temporary = path.with_name(path.name + '.limitation-period.tmp')
    temporary.write_text(json.dumps(scenario, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temporary.replace(path)
    print(f'Обновлено: {path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', nargs='?', type=Path, default=ROOT/'data/scenario.json')
    update(parser.parse_args().scenario)
