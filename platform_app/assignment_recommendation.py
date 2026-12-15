"""Source-backed report suggestions; never creates audit jobs or stores credentials."""
import json
from pathlib import Path
import re
import time
import logging
import httpx
from core.grading_reference import authoring_context
from .model_config import load_model_config, build_auth_headers, build_endpoint, merge_extra, build_thinking_params, parse_extra_body
from .llm_transport import consume_stream
from . import model_debug

HERE = Path(__file__).resolve().parents[1] / 'templates/assignment'
logger = logging.getLogger(__name__)
REASON_FIELDS = {'I': ('iReason', '社会影响力赋值理由'), 'R': ('rReason', '规模和服务范围赋值理由'), 'V': ('vReason', '服务重要性赋值理由')}


def context_for(fields, require_reasons=True):
    parts = fields.get('unitType', '').split(' / ')
    if not fields.get('networkType') or not parts[0]:
        raise ValueError('请先选择网络或系统类型和A/B类单元')
    if require_reasons and not any(fields.get(k) for k in ['iReason', 'rReason', 'vReason']):
        raise ValueError('请先填写至少一项赋值理由')
    reasons = {label: fields.get(key, '') for key, label in REASON_FIELDS.values()}
    description = '\n'.join(label + '：' + value for label, value in reasons.items() if value)
    context = authoring_context(fields['networkType'], parts[-1], parts[0])
    context['reasons'] = reasons
    return context


def messages_for(context):
    payload = {'赋值规则': context['rule_text'], '赋值理由': context['reasons']}
    return [{'role': 'system', 'content': (HERE/'prompt.txt').read_text(encoding='utf-8')},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]


def call_model(context, messages=None):
    config = load_model_config()
    model = config.get('model', '')
    if not config.get('api_key') or not config.get('base_url') or not model:
        raise RuntimeError('模型未配置，请管理员在系统“模型配置”中设置统一模型')
    messages = messages if messages is not None else messages_for(context)
    body = {'model': model, 'messages': messages, 'max_tokens': int(config.get('max_tokens') or 6000),
            'stream': bool(config.get('stream'))}
    if not parse_extra_body(config):
        body.update(build_thinking_params(model, default_disabled=True))
    body, headers = merge_extra(body, build_auth_headers(config), extra_body=config.get('extra_body'), extra_headers=config.get('extra_headers'))
    endpoint = build_endpoint(config['base_url'], config.get('chat_path'))
    timeout_seconds = int(config.get('timeout_seconds') or 65)
    started = time.monotonic()
    model_debug.request(endpoint, body, headers, config.get('api_key'))
    logger.info('赋值推荐开始 model=%s rule=%s chars=%d', model, context.get('rule_set_id'), len(messages[1]['content']))
    try:
        if body.get('stream'):
            with httpx.stream('POST', endpoint, headers=headers, json=body, timeout=httpx.Timeout(timeout_seconds, connect=10)) as response:
                model_debug.update(response_status=response.status_code)
                if response.is_error:
                    response.read()
                    model_debug.update(raw_response=response.text)
                response.raise_for_status()
                def traced_lines():
                    for line in response.iter_lines():
                        model_debug.stream_line(line)
                        yield line
                text, finish = consume_stream(traced_lines())
        else:
            response = httpx.post(endpoint, headers=headers, json=body, timeout=httpx.Timeout(timeout_seconds, connect=10))
            model_debug.update(response_status=response.status_code, raw_response=response.text)
            response.raise_for_status()
            choice = response.json()['choices'][0]
            text, finish = choice['message']['content'], choice.get('finish_reason')
        model_debug.update(finish_reason=finish)
        if finish == 'length':
            raise RuntimeError('模型输出达到长度限制，未生成完整建议，请精简理由后重试')
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
        logger.info('赋值推荐返回 elapsed=%.1fs', time.monotonic()-started)
        result = json.loads(text)
        if isinstance(result, dict):
            result['_model'] = str(body.get('model') or model)
        return result
    except httpx.TimeoutException:
        logger.warning('赋值推荐超时 elapsed=%.1fs', time.monotonic()-started)
        raise RuntimeError(f'模型响应超时（{timeout_seconds}秒），请稍后重试或精简理由；现有赋值未修改') from None
    except httpx.HTTPStatusError as error:
        logger.warning('赋值推荐网关失败 status=%s', error.response.status_code)
        raise RuntimeError(f'模型网关返回HTTP {error.response.status_code}，请稍后重试；现有赋值未修改') from None
    except RuntimeError:
        raise
    except Exception:
        # Upstream errors may echo headers or request data; never expose them.
        raise RuntimeError('模型调用失败或返回格式不正确，请稍后重试') from None


def checked_result(reply, context):
    if not isinstance(reply, dict) or not isinstance(reply.get('elements'), list):
        raise RuntimeError('模型未返回有效的三要素结构')
    items = reply['elements']
    if len(items) != 3 or any(not isinstance(item, dict) for item in items) or {item.get('element') for item in items} != {'I', 'R', 'V'}:
        raise RuntimeError('模型未完整返回I、R、V，未采纳结果')
    elements = []
    for symbol in 'IRV':
        raw = next(item for item in items if item['element'] == symbol)
        value = raw.get('value')
        if 'value' not in raw or (value is not None and (type(value) is not int or not 1 <= value <= 5)):
            raise RuntimeError('模型赋值必须为1至5整数或空值，未采纳结果')
        reason = raw.get('reason')
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise RuntimeError('模型未返回有效的简短说明，请重试')
        if not context['reasons'].get(REASON_FIELDS[symbol][1], '').strip():
            value, reason = None, '尚未填写该项赋值理由。'
        element_key = dict(I='social_impact', R='scale_scope', V='service_importance')[symbol]
        if context.get('tables') is not None and not any(t.get('element') == element_key for t in context['tables']):
            value, reason = None, '当前分类未配置该要素赋值规则，需人工校核。'
        elements.append(dict(element=symbol, value=value, reason=reason.strip()))
    return dict(elements=elements, status='complete' if all(item['value'] is not None for item in elements) else 'needs_information')


def recommend(fields):
    context = context_for(fields)
    return checked_result(call_model(context), context)


def guidance_quote_matches(quote, rule):
    # HTML line breaks are presentation, just like the model's plain newlines.
    # Preserve all words, numeric thresholds and punctuation during matching.
    compact = lambda value: re.sub(r'\s+', '', re.sub(r'<br\s*/?>', '\n', value, flags=re.I))
    extracted = compact(quote).rstrip('。；，,;')
    if not extracted:
        return False
    if extracted in compact(rule):
        return True
    # Accept a model joining actual rows from the same table with semicolons.
    # Match each complete row, including its value, rather than stripping all
    # punctuation (which could change decimals or combine unrelated values).
    rows = [compact(part).rstrip('。；，,;').strip('|') for part in re.split(r'[；;\n]+', quote) if part.strip()]
    if len(rows) < 2 or any('|' not in row for row in rows):
        return False
    tables, current = [], set()
    for line in rule.splitlines():
        if line.strip().startswith('|'):
            current.add(compact(line).strip('|'))
        elif current:
            tables.append(current)
            current = set()
    if current:
        tables.append(current)
    return any(all(row in table for row in rows) for table in tables)


def writing_guidance(fields):
    # Only classification is needed: do not invent facts or require reasons first.
    context = context_for({key: fields.get(key, '') for key in ['networkType', 'unitType']}, require_reasons=False)
    messages = [dict(role='system', content=(HERE/'writing_guidance_prompt.txt').read_text(encoding='utf-8')),
                dict(role='user', content=json.dumps(dict(classification=context['resolved_classification_path'], assignment_rules=context['rule_text'], mapping_note=context['mapping_note']), ensure_ascii=False))]
    reply = call_model(context, messages=messages)
    elements = reply.get('elements') if isinstance(reply, dict) else None
    if not isinstance(elements, list) or len(elements) != 3 or any(not isinstance(e, dict) for e in elements) or {e.get('element') for e in elements} != {'I', 'R', 'V'}:
        raise RuntimeError('模型未完整返回三项填写要点，请重试')
    checked = []
    for symbol in 'IRV':
        element = next(e for e in elements if e['element'] == symbol)
        items = element.get('items')
        if not isinstance(items, list) or not 0 <= len(items) <= 3:
            raise RuntimeError('模型填写要点数量不正确，请重试')
        for item in items:
            if not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k].strip() or len(item[k]) > 2000 for k in ['label', 'instruction', 'why', 'quote']):
                raise RuntimeError('模型填写要点格式不正确，请重试')
            if not guidance_quote_matches(item['quote'], context['rule_text']):
                raise RuntimeError('填写要点的规则引用无法核对，请重试')
        note = element.get('note', '')
        if not isinstance(note, str) or len(note) > 2000:
            raise RuntimeError('模型适用说明格式不正确，请重试')
        description = element.get('description', '')
        if not isinstance(description, str) or len(description) > 2000:
            raise RuntimeError('模型填写说明格式不正确，请重试')
        description = description.strip() or '请提供以下内容：' + '；'.join(item['instruction'] for item in items)
        # Check requests clause by clause: a negation is not an extra requirement.
        def unsupported(text):
            extras = ['统计口径', '统计时间', '时间点', '截止时间', '截止日期', '数据来源', '统计截止', '统计日期', '采集时间']
            for clause in re.split(r'[，,。；;！!？?\n]|但是?|不过|仍需|另需|还需|(?:并|且|同时)(?:请|需|要求)', text):
                for term in extras:
                    if term not in clause or term in context['rule_text']:
                        continue
                    for match in re.finditer(re.escape(term), clause):
                        prefix = clause[:match.start()]
                        if not re.search(r'(?:无需|无须|不必|不用|不需要|不得|不要|不要求|不应|不能|未要求)[^，,。；;！!？?]{0,30}$', prefix):
                            return True
            return False

        safe_items = [item for item in items if not unsupported(item['instruction'])]
        adjusted = len(safe_items) != len(items) or unsupported(description)
        if adjusted:
            # Never show unsupported requirements or fail all three elements for one
            # optional-writing embellishment. Fall back to the checked facts only.
            if safe_items:
                description = '本项可围绕以下内容组织表述：' + '；'.join(item['instruction'].rstrip('。；') for item in safe_items) + '。请结合本系统的实际情况填写。'
            else:
                label = {'I':'社会影响力', 'R':'规模和服务范围', 'V':'服务重要性'}[symbol]
                description = f'本项请参照上方赋值原文中关于{label}的判别条件，说明本系统对应的实际情况。填写内容围绕原文涉及的条件展开即可，无需补充其他信息。'
        checked.append(dict(element=symbol, description=description, items=[{k:item[k] for k in ['label','instruction','why','quote']} for item in safe_items], note=note, adjusted=adjusted))
    return dict(elements=checked, classification_path=context['resolved_classification_path'], mapping_note=context['mapping_note'], source_issues=context['source_issues'])
