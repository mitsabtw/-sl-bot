"""The bot's own records (what was posted, which comments were answered). Lives on the `state` branch."""
import os

from . import util

VERSION = 1


def state_dir():
    return os.environ.get('BOT_STATE') or util.path('.state')


def state_path():
    return os.path.join(state_dir(), 'state.json')


def load():
    s = util.load_json(state_path(), None) or {}
    s.setdefault('version', VERSION)
    s.setdefault('posts', {})        # pid -> {media_id, posted_at, permalink, comments{}, reveal{}, ...}
    s.setdefault('pending', None)    # a reel container that is not published yet
    s.setdefault('replied', {})      # comment id -> time
    s.setdefault('reply_times', [])  # times of replies in the last 24 h (daily cap)
    s.setdefault('recent_replies', [])
    s.setdefault('reply_pause_until', 0)
    s.setdefault('alerts', {})       # alert key -> issue number
    s.setdefault('token', {})
    s.setdefault('days', {})         # local day -> {posted, attempts, skipped}
    s.setdefault('ig', {})
    return s


def save(state):
    util.save_json(state_path(), state)


def prune(state, now):
    state['replied'] = {k: v for k, v in state['replied'].items() if now - v < 12 * 86400}
    state['reply_times'] = [t for t in state['reply_times'] if now - t < 86400]
    state['recent_replies'] = state['recent_replies'][-120:]
    keep = sorted(state['days'])[-14:]
    state['days'] = {k: state['days'][k] for k in keep}
