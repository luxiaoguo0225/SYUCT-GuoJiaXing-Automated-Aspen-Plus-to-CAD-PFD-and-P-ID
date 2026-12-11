"""Keep project decisions bound to the BKP and preserve competing observations."""

import re


DOMAINS = {'topology', 'section', 'value', 'symbol', 'connection', 'control'}


def check_project_review(review, source):
    digest = review.get('source_sha256')
    if 'source_sha256' in review and (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)):
        raise ValueError('source_sha256 需要是当前 BKP 的 64 位十六进制 SHA-256')
    if digest and digest.lower() != source.get('sha256', '').lower():
        raise ValueError('审阅文件关联的 BKP SHA-256 与当前源不一致。请复核项目审阅结论。')
    entries = review.get('conflicts', [])
    if 'conflicts' in review and not digest:
        raise ValueError('登记跨源冲突时须填写当前 BKP 的 source_sha256')
    if not isinstance(entries, list):
        raise ValueError('conflicts 必须是数组')
    for entry in entries:
        if not text_field(entry, 'domain') or entry['domain'] not in DOMAINS or not text_field(entry, 'subject'):
            raise ValueError('冲突项需要有效 domain 和 subject')
        observations = entry.get('observations')
        if (not isinstance(observations, list) or len(observations) < 2 or
                any(not all(text_field(row, key) for key in ('source', 'reference', 'finding')) for row in observations)):
            raise ValueError(f'{entry["subject"]} 需要至少两条含来源、位置和读数的观察记录')
        decision = entry.get('decision')
        if 'decision' in entry and not all(text_field(decision, key) for key in ('conclusion', 'basis')):
            raise ValueError(f'{entry["subject"]} 的决议需要结论及取舍依据')
    return entries


def text_field(record, key):
    return isinstance(record, dict) and isinstance(record.get(key), str) and bool(record[key].strip())
