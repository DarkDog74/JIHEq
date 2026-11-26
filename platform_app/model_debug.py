"""In-memory, owner-scoped administrator diagnostics for report model calls."""
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
import re
import threading
import time
import uuid

_active = ContextVar('report_model_debug', default=None)
_records = OrderedDict()
_lock = threading.RLock()
_sensitive = re.compile(r'^(?:api[-_]?key|authorization|password|secret|access[-_]?token|refresh[-_]?token|x-api-key)$', re.I)


def _scrub(value, secrets):
    if isinstance(value, dict):
        return {str(k): '[已脱敏]' if _sensitive.match(str(k)) else _scrub(v, secrets) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in sorted(secrets, key=len, reverse=True):
            if secret:
                value = value.replace(secret, '[已脱敏]')
        value = re.sub(r'(?i)([?&](?:api_key|key|token|access_token)=)[^&\s"]+', r'\1[已脱敏]', value)
        value = re.sub(r'(https?://)[^/@\s]+:[^/@\s]+@', r'\1[已脱敏]@', value)
    return value


@contextmanager
def capture(owner, operation):
    entry = None
    if owner:
        entry = dict(id=uuid.uuid4().hex, owner=owner, operation=operation,
                     started_at=datetime.now(timezone.utc).isoformat(), status='running',
                     elapsed_ms=0, request=None, raw_response='', response_status=None,
                     result=None, error='', _secrets=set(), _started=time.monotonic())
        with _lock:
            _records[entry['id']] = entry
            while len(_records) > 100:
                _records.popitem(last=False)
    token = _active.set(entry)
    try:
        yield
    except Exception as error:
        update(status='error', error=str(error))
        raise
    else:
        update(status='complete')
    finally:
        if entry is not None:
            with _lock:
                entry['_secrets'].clear()
        _active.reset(token)


def update(**values):
    entry = _active.get()
    if entry is not None:
        with _lock:
            entry.update(_scrub(values, entry['_secrets']))
            entry['elapsed_ms'] = round((time.monotonic()-entry['_started'])*1000)


def request(endpoint, body, headers, api_key):
    entry = _active.get()
    if entry is not None:
        with _lock:
            entry['_secrets'].update(str(value) for key,value in headers.items() if value and key.lower() not in {'content-type','accept'})
            if api_key:
                entry['_secrets'].add(str(api_key))
            def collect(value):
                if isinstance(value, dict):
                    for key,item in value.items():
                        if _sensitive.match(str(key)) and isinstance(item, str) and item:
                            entry['_secrets'].add(item)
                        else:
                            collect(item)
                elif isinstance(value, (list, tuple)):
                    for item in value:
                        collect(item)
            collect(body)
        update(request=dict(endpoint=endpoint, headers={key:'[已脱敏]' for key in headers}, body=body))


def stream_line(line):
    entry = _active.get()
    if entry is not None:
        with _lock:
            entry['raw_response'] += _scrub(line, entry['_secrets']) + '\n'


def result(value):
    update(result=value)
    return value


def list_for(owner):
    with _lock:
        entries = [entry for entry in _records.values() if entry['owner'] == owner][-10:]
        result = []
        for entry in reversed(entries):
            public = {key:value for key,value in entry.items() if key != 'owner' and not key.startswith('_')}
            if entry['status'] == 'running':
                public['elapsed_ms'] = round((time.monotonic()-entry['_started'])*1000)
            result.append(deepcopy(public))
        return result
