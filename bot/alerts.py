"""Problems are reported as issues in this repository; GitHub e-mails them to the owner."""
import json
import os
import urllib.request

from . import util

FOOTER = '\n\n---\nBu kaydı bot açtı. Sorun düzelince kendisi kapatır.'


def _github(method, path, payload=None):
    api = os.environ.get('GITHUB_API_URL', 'https://api.github.com').rstrip('/')
    repo = os.environ.get('GITHUB_REPOSITORY')
    token = os.environ.get('GITHUB_TOKEN')
    if not (repo and token):
        return None
    req = urllib.request.Request('%s/repos/%s%s' % (api, repo, path), method=method,
                                 data=None if payload is None else json.dumps(payload).encode('utf-8'),
                                 headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                                          'Content-Type': 'application/json', 'User-Agent': 'shufflebot', 'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b'{}')
    except Exception as e:      # an alert that cannot be sent must not stop the bot
        util.log('uyarı GitHub\'a yazılamadı (%s)' % type(e).__name__)
        return None


def raise_alert(ctx, key, title, body):
    """Open an issue once per problem. Returns True when a new alert was recorded."""
    state = ctx.state
    if key in state['alerts']:
        return False
    util.log('UYARI:', title)
    if ctx.dry:
        return False
    r = _github('POST', '/issues', {'title': title, 'body': body + FOOTER})
    number = (r or {}).get('number')
    if number or not os.environ.get('GITHUB_REPOSITORY'):
        state['alerts'][key] = number or 0
    return True


def clear(ctx, key, note='Düzeldi.'):
    state = ctx.state
    if key not in state['alerts'] or ctx.dry:
        return
    number = state['alerts'].pop(key)
    util.log('uyarı kapandı:', key)
    if number:
        _github('POST', '/issues/%s/comments' % number, {'body': note})
        _github('PATCH', '/issues/%s' % number, {'state': 'closed'})
