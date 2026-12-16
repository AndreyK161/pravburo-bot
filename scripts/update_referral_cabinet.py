"""Insert the partner cabinet message into the existing referral scenario."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]
BLOCK_ID = 'referral_partner_cabinet'
IMAGE_NAME = 'referral_partner_cabinet.png'
TEXT = '''<b>Что будет после того, как вы порекомендуете Правбюро?</b>

Мы сделали личный кабинет, чтобы вы могли в любой момент проверить, что происходит с вашей рекомендацией и когда ждать выплату.

В личном кабинете можно:
🔹 Посмотреть, сколько человек перешли по ссылке, оставили заявку и заключили договор.
🔹 Увидеть, кого вы порекомендовали и на каком этапе каждый из тех, кто к нам обратился.
🔹 Проверить, сколько вам начислили, сколько уже перечислили и какие суммы ещё ждут выплаты.
🔹 Посмотреть свой уровень партнёра и узнать, сколько договоров осталось до следующего.
🔹 Найти ответы на частые вопросы — например, как закрепить рекомендацию за собой и когда начисляется вознаграждение.

🤌🏻У нас есть партнёры, которые рекомендуют Правбюро регулярно и за месяц получают на этом сумму, сопоставимую с полноценной зарплатой.'''


def update(scenario_path: Path):
    scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
    blocks = scenario['blocks']
    rewards = blocks['referral_rewards']
    if 'referral_share_contact' not in blocks:
        raise ValueError('Не найден существующий блок передачи контакта')
    if BLOCK_ID in blocks and rewards.get('auto_next') != BLOCK_ID:
        raise ValueError('Блок личного кабинета уже есть в другой цепочке. Нужна проверка сценария.')
    old_targets = rewards.get('auto_next')
    old_delay = rewards.get('auto_next_delay', 0)
    cabinet = blocks.get(BLOCK_ID, {}).copy()
    cabinet.update({
        'type': 'document', 'file': IMAGE_NAME, 'html': True, 'text': TEXT,
        'buttons': [{'text': 'Передать контакт', 'next': 'referral_share_contact'}],
        'name': 'Реферальная программа: личный кабинет',
    })
    if old_targets != BLOCK_ID:
        if old_targets:
            cabinet['auto_next'] = old_targets
            cabinet['auto_next_delay'] = old_delay
        else:
            cabinet.pop('auto_next', None)
            cabinet.pop('auto_next_delay', None)
    blocks[BLOCK_ID] = cabinet
    rewards['buttons'] = []
    rewards['auto_next'] = BLOCK_ID
    rewards['auto_next_delay'] = 0

    image_path = scenario_path.parent / 'files' / IMAGE_NAME
    image_path.parent.mkdir(parents=True, exist_ok=True)
    copyfile(ROOT / 'scripts/assets' / IMAGE_NAME, image_path)
    original = scenario_path.read_text(encoding='utf-8')
    updated = json.dumps(scenario, ensure_ascii=False, indent=2) + '\n'
    if json.loads(original) == scenario:
        print('Сценарий уже обновлён. Изображение установлено.')
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = scenario_path.with_name(f'scenario_before_referral_cabinet_{stamp}.json')
    backup.write_text(original, encoding='utf-8')
    temporary = scenario_path.with_name(scenario_path.name + '.referral-cabinet.tmp')
    temporary.write_text(updated, encoding='utf-8')
    temporary.replace(scenario_path)
    print(f'Обновлено: {scenario_path}\nРезервная копия: {backup}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', nargs='?', type=Path, default=ROOT / 'data/scenario.json')
    args = parser.parse_args()
    update(args.scenario)
