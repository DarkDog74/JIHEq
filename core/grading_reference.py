"""Versioned classification and scoring facts shared by audits and authoring.

Conditions remain source text. Ancestor bindings are candidates, not automatic
inheritance; unknown classifications never fall back to another category.
"""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import re
import unicodedata

REFERENCE_PATH = Path(__file__).resolve().parents[1] / 'Reference_documents/grading-reference.json'


def normalize(value):
    text = unicodedata.normalize('NFKC', str(value or ''))
    return re.sub(r'[\s－—–-]+', '', text).replace('其它', '其他').casefold()


@lru_cache(maxsize=1)
def load_reference():
    raw = REFERENCE_PATH.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'))
    if data['schema_version'] != '1.0.0':
        raise ValueError('不支持的定级依据数据版本')
    # Keep the shipped snapshot immutable; consumers do not mutate this object.
    data['metadata']['sha256'] = hashlib.sha256(raw).hexdigest()
    return data


def nodes():
    for network in load_reference()['network_types']:
        if network['is_retired']:
            continue
        yield network, [network]
        for a in network['a_units']:
            if a['is_retired']:
                continue
            yield a, [network, a]
            for b in a['b_units']:
                if not b['is_retired']:
                    yield b, [network, a, b]


def taxonomy():
    tree = {}
    for node, path in nodes():
        if node['level'] == 'type':
            tree[node['name']] = []
        elif node['level'] == 'a':
            tree[path[0]['name']].append({'A类单元': node['name'],
                'B类单元': [b['name'] for b in node['b_units'] if not b['is_retired']]})
    return {'types': list(tree), 'tree': tree, 'metadata': load_reference()['metadata']}


def resolve(keyword, network=None, a_unit=None):
    hits = [(n, p) for n, p in nodes() if normalize(n['name']) == normalize(keyword)
            and (not network or normalize(p[0]['name']) == normalize(network))
            and (not a_unit or len(p) > 1 and normalize(p[1]['name']) == normalize(a_unit))]
    # A network's exact name takes precedence over a same-named child.
    top = [hit for hit in hits if hit[0]['level'] == 'type'] if not network else []
    hits = top or hits
    return hits[0] if len(hits) == 1 else None


def rules_for(path, descendants=False):
    ids = {node['id'] for node in path}
    target = path[-1]['id']
    return [r for r in load_reference()['evaluation_rules'] if any(
        s['target_id'] in ids or descendants and target in s['path_ids']
        for s in r['scopes'])]


def render_rules(rules, path):
    lines = ['版本：' + load_reference()['metadata']['system_version'],
        '选择路径：' + ' → '.join(n['name'] for n in path),
        '适用范围须逐表核对。父级绑定仅为候选，不代表所有子类自动继承；无适用配置不得套用其他或补为1。']
    for node in path:
        if node.get('remark'):
            lines.append(node['name'] + '备注：' + node['remark'])
    for rule in rules:
        lines.extend(['', f"## {rule['doc_section']} 表{rule['doc_table_no'] or '无表号'} {rule['title']}",
            f"规则ID：{rule['id']}；要素：{rule['element_name']}；指标：{rule['metric_code'] or '未拆分'}；来源：{rule['source']}",
            '显式适用范围：' + '；'.join(' → '.join(s['path_names']) for s in rule['scopes'])])
        if rule['note']:
            lines.append('组合及赋值说明：' + rule['note'])
        lines.extend(['| 条件原文 | 分值 |', '| --- | --- |'])
        for item in rule['items']:
            condition = '无条件固定赋值' if item['is_unconditional'] else item['condition_text']
            lines.append(f"| {str(condition).replace('|', '／').replace(chr(10), '<br>')} | {item['score']} |")
    if not rules:
        lines.append('未配置候选赋值规则，需人工校核。')
    return '\n'.join(lines)


def context_for_keyword(keyword):
    hit = resolve(keyword)
    if hit is None:
        return {'匹配状态': '分类未唯一匹配', '匹配依据': str(keyword),
                '参考版本': load_reference()['metadata'], '候选赋值规则': []}
    node, path = hit
    rules = rules_for(path, descendants=True)
    return {'匹配状态': '分类精确匹配', '匹配依据': str(keyword),
            '分类路径': [n['name'] for n in path], '单元代码': node.get('code'),
            '参考版本': load_reference()['metadata'], '候选赋值规则': rules,
            '赋值规则原文': render_rules(rules, path)}


def authoring_context(network, unit, a_unit):
    hit = resolve(unit, network, a_unit)
    if hit is None:
        raise ValueError('所选分类未在当前定级依据中唯一匹配，请重新选择；不会自动套用其他系统')
    node, path = hit
    rules = rules_for(path)
    return {'resolved_classification_path': [n['name'] for n in path],
        'rule_set_id': node['id'], 'fallback_to_other': False,
        'mapping_note': '按显式范围提供当前单元及祖先配置候选，须核对适用条件；未配置项需人工校核。',
        'rule_text': render_rules(rules, path), 'tables': rules,
        'source_issues': [] if rules else [{'message': '该单元未配置赋值规则'}],
        'reference_version': load_reference()['metadata']}


def level_for_k(value):
    matches = [r['grade'] for r in load_reference()['grade_mappings']
        if (value >= r['k_min'] if r['k_min_inclusive'] else value > r['k_min'])
        and (value <= r['k_max'] if r['k_max_inclusive'] else value < r['k_max'])]
    return matches[0] if len(matches) == 1 else None
