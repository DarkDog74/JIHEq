"""Resolve a classification and prepare source-backed model messages (no API calls)."""
import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent


def normalize(value):
    return re.sub(r'\s+', '', str(value or '')).replace('－', '-').replace('—', '-').replace('（', '(').replace('）', ')')


def retrieve(system_type, unit, description='', a_unit=None, corpus=None):
    data = corpus or json.loads((HERE/'分类赋值语料.json').read_text(encoding='utf-8'))
    alias_map = next((v for k,v in data.get('unit_aliases',{}).items()
                      if normalize(k)==normalize(system_type)),{})
    resolved_unit = next((v for k,v in alias_map.items() if normalize(k)==normalize(unit)),unit)
    candidates = [r for r in data['routes'] if normalize(r['system_type']) == normalize(system_type)
                  and normalize(r['unit']) == normalize(resolved_unit)
                  and (not a_unit or normalize(r['a_unit']) == normalize(a_unit))]
    if len(candidates) > 1:
        raise ValueError('分类存在多个候选，请提供A类单元：'+json.dumps([r['classification_path'] for r in candidates],ensure_ascii=False))
    if candidates:
        r = candidates[0]
        sid = r['rule_set_id']
        path = r['classification_path']
        note = r['mapping_note']
        fallback = sid == data['fallback_rule_set_id']
        policy = r['mapping_policy']
    else:
        sid = data['fallback_rule_set_id']
        path = ['其他', '其他']
        note = '原输入未匹配系统类型与单元的完整组合，按用户确认暂归其他业务系统。'
        fallback = True
        policy = 'P01'
    rs = data['rule_sets'][sid]
    return {'input_classification': {'system_type':system_type,'unit':unit,'a_unit':a_unit},
            'resolved_classification_path':path,'rule_set_id':sid,'fallback_to_other':fallback,
            'unit_alias_applied':resolved_unit if resolved_unit != unit else None,
            'mapping_policy':policy,'mapping_note':note,'description':description,
            'rule_text':rs['rule_text'],'tables':rs['tables'],
            'source_issues':rs['source_issues'],
            'section_sources':[{'id':s['id'],'title':s['title'],'source_lines':s['source_lines']}
                               for s in rs['sections']]}


def messages_for(context):
    return [{'role':'system','content':(HERE/'赋值判断提示词.txt').read_text(encoding='utf-8')},
            {'role':'user','content':json.dumps(context,ensure_ascii=False,indent=2)}]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--system-type',required=True)
    p.add_argument('--unit',required=True)
    p.add_argument('--a-unit')
    p.add_argument('--description',default='')
    p.add_argument('--description-file',type=Path)
    p.add_argument('--output',type=Path)
    args=p.parse_args()
    desc=args.description_file.read_text(encoding='utf-8-sig') if args.description_file else args.description
    context=retrieve(args.system_type,args.unit,desc,args.a_unit)
    result={'context':context,'messages':messages_for(context) if desc else None,
            'execution_note':'已准备检索结果/模型消息，未调用模型，未生成已判定等级。'}
    text=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
    if args.output:
        args.output.write_text(text,encoding='utf-8')
    else:
        print(text)


if __name__=='__main__':
    main()
