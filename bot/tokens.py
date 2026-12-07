"""Which access token to use, and the weekly refresh.

IG_TOKEN (a repository secret) is the token the owner pasted. A refreshed token that differs from it is kept in the
state file, sealed with a key derived from IG_TOKEN itself, so only someone who already holds the secret can open it.
"""
import hashlib

from . import crypto, util
from .api import ApiError

DAY = 86400


def wrap_key(secret_token):
    return hashlib.sha256(b'shufflebot token wrap v1:' + secret_token.encode('utf-8')).hexdigest()


def current(state, secret_token):
    t = state.get('token') or {}
    if t.get('enc'):
        try:
            token = crypto.unseal(wrap_key(secret_token), t['enc']).decode('utf-8')
            util.protect(token)
            return token, 'yenilenmiş'
        except crypto.BadKey:
            state['token'] = {}          # the secret was replaced by hand: start again from it
    return secret_token, 'secret'


def refresh_due(state, cfg, now):
    t = state['token']
    first = t.setdefault('first_seen', now)
    last = t.get('refreshed_at') or first
    return now - first >= DAY and now - last >= cfg['token_refresh_days'] * DAY


def refresh(client, state, secret_token, now):
    r = client.refresh()
    new = str(r.get('access_token') or '')
    if not new:
        raise ApiError(200, 0, 0, 'yenileme cevabında anahtar yok')
    util.protect(new)
    t = state['token']
    t['refreshed_at'] = now
    if r.get('expires_in'):
        t['expires_at'] = now + int(r['expires_in'])
    if new != secret_token:
        t['enc'] = crypto.seal(wrap_key(secret_token), new)
    else:
        t.pop('enc', None)
    client.token = new


def days_left(state, now):
    exp = (state.get('token') or {}).get('expires_at')
    return None if not exp else (exp - now) / DAY
