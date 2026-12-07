"""Clock, sleeping, logging and json files. The clock can be driven by tests (BOT_NOW)."""
import datetime as dt
import json
import os
import time

_virtual = 0.0          # seconds slept so far when the clock is simulated
_secrets = set()        # values that must never reach the (public) run log
LOG_OFFSET = 0          # hours from UTC for the times shown in the log (set from config.json)


def now():
    """Unix time. With BOT_NOW set, time only moves when sleep() is called."""
    base = os.environ.get('BOT_NOW')
    return float(base) + _virtual if base else time.time()


def sleep(seconds):
    global _virtual
    if seconds <= 0:
        return
    if os.environ.get('BOT_NOW'):
        _virtual += seconds
    else:
        time.sleep(seconds)


def reset_clock():
    global _virtual
    _virtual = 0.0


def protect(value):
    """Register a secret: it is masked in everything log() prints, and in the Actions log."""
    if value and len(value) >= 8 and value not in _secrets:
        _secrets.add(value)
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            print('::add-mask::' + value, flush=True)


def redact(text):
    for s in _secrets:
        text = text.replace(s, '***')
    return text


def local(ts, offset_hours):
    return dt.datetime.fromtimestamp(ts + offset_hours * 3600, dt.timezone.utc)


def day(ts, offset_hours):
    return local(ts, offset_hours).strftime('%Y-%m-%d')


def stamp(ts, offset_hours):
    return local(ts, offset_hours).strftime('%d.%m %H:%M')


def log(*parts):
    line = ' '.join(str(p) for p in parts)
    print(redact('[%s] %s' % (local(now(), LOG_OFFSET).strftime('%H:%M:%S'), line)), flush=True)


def parse_ts(value):
    """Instagram timestamps look like 2017-05-19T23:27:28+0000."""
    if not value:
        return 0.0
    v = value.strip().replace('Z', '+0000')
    if len(v) >= 6 and v[-3] == ':' and v[-6] in '+-':
        v = v[:-3] + v[-2:]
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%S.%f%z'):
        try:
            return dt.datetime.strptime(v, fmt).timestamp()
        except ValueError:
            pass
    return 0.0


def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write('\n')
    os.replace(tmp, path)


def root():
    return os.path.abspath(os.environ.get('BOT_ROOT') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))


def path(*parts):
    return os.path.join(root(), *parts)
