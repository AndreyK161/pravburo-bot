"""Attribution belongs to a link, never to a duplicated content scenario."""
import re

LEGACY_CAMPAIGNS = {'flow127': 1, 'plus': 2, 'arest': 3, 'vki': 4,
                    'stas127': 5, 'stasplus': 6, 'stasarest': 7, 'stasvki': 8}


def entry_campaign(payload, attribution=None):
    data = attribution or {}
    key = data.get('bot_block') or str(payload or '').split('_')[0]
    if key in LEGACY_CAMPAIGNS:
        return LEGACY_CAMPAIGNS[key]
    source = str(data.get('utm_source') or '').lower()
    if not source and payload:
        parts = str(payload).split('_')
        source = parts[1].lower() if len(parts) > 1 else ''
    if 'instagram' not in source:
        return 0
    values = [str(data.get(name) or '').lower() for name in ('utm_campaign', 'utm_content', 'utm_term')]
    if not attribution and payload:
        values.extend(str(payload).lower().split('_')[2:])
    tokens = set(re.split(r'[^a-zа-я0-9]+', ' '.join(values)))
    for tag, number in [('127', 1), ('plus', 2), ('плюс', 2), ('arest', 3), ('арест', 3), ('vki', 4), ('вки', 4)]:
        if tag in tokens:
            return number + (4 if 'stas' in source else 0)
    return 0
