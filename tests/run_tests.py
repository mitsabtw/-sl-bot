#!/usr/bin/env python3
"""End-to-end tests against the fake Instagram server.  python3 tests/run_tests.py
Nothing here talks to the real Instagram: every address points at 127.0.0.1."""
import calendar
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

from bot import crypto, main, store, textgen, tokens, util  # noqa: E402
from fake_ig import Fake  # noqa: E402

KEY = 'ab' * 32
IG_TOKEN = 'IGAAtestTOKEN0000000000000000000001'
FB_TOKEN = 'EAAtestTOKEN00000000000000000000002'
PIDS = ['p37', 'p38', 'p39', 'p40', 'p41']
ANSWERS = {'p37': 3, 'p38': 11, 'p39': 6, 'p40': 4, 'p41': 1}
OFF = 3
ROUNDS = {'enabled': True, 'max_minutes': 170, 'pause_s': [150, 240], 'fresh_post_minutes': 90, 'fresh_pause_s': 240,
          'wait_for_post_minutes': 20, 'max_api_usage': 70}


def ts(text):
    """'2026-12-10 19:50' in Istanbul time -> unix seconds."""
    return calendar.timegm(time.strptime(text, '%Y-%m-%d %H:%M')) - OFF * 3600


class Env:
    def __init__(self, token=IG_TOKEN, cfg=None, queue=None):
        self.dir = tempfile.mkdtemp(prefix='slbot-test-')
        real_posts = json.load(open(os.path.join(REPO, 'posts.json'), encoding='utf-8'))
        self.posts = {p: dict(real_posts[p]) for p in PIDS}
        config = json.load(open(os.path.join(REPO, 'config.json')))
        config['paused'] = False
        config['own_comments'] = [{'key': 'pinned', 'delay_s': 8}, {'key': 'ytinv', 'delay_s': 50}, {'key': 'roblox', 'delay_s': 50}]
        config['replies'] = {'enabled': True, 'per_run': 4, 'gap_s': [25, 70], 'daily_cap': 180, 'max_media': 8, 'media_lookback_days': 7,
                             'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6}
        config['rounds'] = {'enabled': False}
        config.update(cfg or {})
        os.makedirs(os.path.join(self.dir, 'docs/media'))
        for i, p in enumerate(PIDS):
            for k in ('video', 'cover'):
                open(os.path.join(self.dir, self.posts[p][k]), 'wb').write(os.urandom(3000 + 100 * i))
        json.dump(config, open(os.path.join(self.dir, 'config.json'), 'w'))
        json.dump(queue if queue is not None else [{'id': p} for p in PIDS], open(os.path.join(self.dir, 'queue.json'), 'w'))
        json.dump(self.posts, open(os.path.join(self.dir, 'posts.json'), 'w'))
        self.reveal = {p: '✅ ANSWER: #%d test reveal for %s' % (n, p) for p, n in ANSWERS.items()}
        open(os.path.join(self.dir, 'secrets.enc'), 'w').write(crypto.seal(KEY, json.dumps({p: {'n': n, 'reveal': self.reveal[p]} for p, n in ANSWERS.items()})))
        self.fake = Fake(util.now, self.dir)
        self.fake.tokens[token] = 'ig' if token.startswith('IG') else 'fb'
        self.token, self.key = token, KEY
        self.hosts = 'a=%s/files/a' % self.fake.url
        self.out = ''

    def tick(self, when, mode='tick', started=None, round=None):
        """One round. `started` is when the run this round belongs to began (default: now); `round` is its number
        within that run as tools/run.sh counts it (1 = the round that counts everything; default: not told).
        Afterwards self.next holds what the bot asked the runner script for: '240', '90 retry' or None."""
        when = ts(when) if isinstance(when, str) else when
        started = when if started is None else (ts(started) if isinstance(started, str) else started)
        ask = os.path.join(self.dir, 'next')
        if os.path.exists(ask):
            os.remove(ask)
        os.environ.pop('BOT_ROUND', None)
        if round is not None:
            os.environ['BOT_ROUND'] = str(round)
        os.environ.update({'BOT_ROOT': self.dir, 'BOT_STATE': os.path.join(self.dir, '.state'), 'BOT_NOW': str(when),
                           'BOT_NEXT_FILE': ask, 'BOT_RUN_STARTED': str(started),
                           'BOT_API_BASE': self.fake.url, 'BOT_MEDIA_BASE': self.hosts, 'IG_TOKEN': self.token, 'BOT_KEY': self.key, 'BOT_SEED': '7',
                           'GITHUB_API_URL': self.fake.url + '/gh', 'GITHUB_REPOSITORY': 'me/repo', 'GITHUB_TOKEN': 'ghs_test', 'NO_PROXY': '127.0.0.1,localhost',
                           'no_proxy': '127.0.0.1,localhost'})
        util.reset_clock()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main.run(mode)
        self.out += buf.getvalue()
        self.last = buf.getvalue()
        self.elapsed = util.now() - float(os.environ['BOT_NOW'])
        self.ended = util.now()
        self.next = open(ask).read().strip() if os.path.exists(ask) else None
        return rc

    def run_rounds(self, when, limit=200):
        """What tools/run.sh does: round after round for as long as the bot asks. Returns the number of rounds."""
        started = ts(when) if isinstance(when, str) else when
        t, n = started, 0
        while n < limit:
            n += 1
            assert self.tick(t, started=started) == 0, self.last
            if not self.next:
                break
            t = self.ended + int(self.next.split()[0])
        return n

    def state(self):
        return json.load(open(os.path.join(self.dir, '.state', 'state.json')))

    def close(self):
        self.fake.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def posts_of(fake, kind):
    return [c for c in fake.calls if c[0] == 'POST' and c[1].endswith('/' + kind)]


TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def dry_run_changes_nothing():
    e = Env()
    m = e.fake.add_media('an older post', ts('2026-12-08 20:00'))
    e.fake.add_comment(m, '7')
    rc = e.tick('2026-12-10 12:00', 'dry')
    assert rc == 0, e.last
    assert not e.fake.writes() and not e.fake.issues, e.fake.writes()
    assert not os.path.exists(os.path.join(e.dir, '.state', 'state.json'))
    assert 'sıradaki video: Track the Sultan (p37)' in e.last and 'sorun yok' in e.last and 'cevaplar: 5/5' in e.last, e.last
    e.close()


@test
def nothing_happens_before_the_window():
    e = Env()
    assert e.tick('2026-12-10 14:18') == 0
    assert not e.fake.writes(), e.fake.writes()
    e.close()


@test
def posts_at_eight_with_three_comments_and_only_once():
    e = Env()
    assert e.tick('2026-12-10 19:50') == 0, e.last
    made = posts_of(e.fake, 'media')
    assert len(made) == 1
    p = made[0][2]
    post = e.posts['p37']
    assert p['media_type'] == 'REELS' and p['caption'] == post['caption'] and p['share_to_feed'] == 'true'
    assert p['video_url'].endswith('/files/a/' + post['video']) and p['cover_url'].endswith('/files/a/' + post['cover'])
    assert len(posts_of(e.fake, 'media_publish')) == 1
    media = e.fake.media[0]
    assert media['timestamp'] >= ts('2026-12-10 20:00') and media['timestamp'] < ts('2026-12-10 20:01'), 'published at the set time'
    texts = [c['text'] for c in reversed(media['comments'])]
    assert texts == [post['pinned'], post['ytinv'], post['roblox']], texts
    s = e.state()
    assert s['posts']['p37']['media_id'] == media['id'] and set(s['posts']['p37']['comments']) == {'pinned', 'ytinv', 'roblox'}
    assert s['days']['2026-12-10']['posted'] == 'p37' and s['pending'] is None
    before = len(e.fake.writes())
    assert e.tick('2026-12-10 20:18') == 0 and e.tick('2026-12-10 21:48') == 0
    assert len(e.fake.writes()) == before, 'no second post, no repeated comments'
    assert e.tick('2026-12-11 19:48') == 0
    assert e.state()['posts']['p38']['media_id'] == e.fake.media[0]['id'] and e.posts['p38']['caption'] == e.fake.media[0]['caption']
    e.close()


@test
def only_the_configured_comments_are_written():
    e = Env(cfg={'own_comments': [{'key': 'pinned', 'delay_s': 8}]})
    e.tick('2026-12-10 19:50'), e.tick('2026-12-10 20:18')
    assert [c['text'] for c in e.fake.media[0]['comments']] == [e.posts['p37']['pinned']]
    e.close()


@test
def the_shipped_settings_are_sane():
    live = json.load(open(os.path.join(REPO, 'config.json')))
    posts = json.load(open(os.path.join(REPO, 'posts.json'), encoding='utf-8'))
    queue = json.load(open(os.path.join(REPO, 'queue.json')))
    assert all(c['key'] in ('pinned', 'ytinv', 'roblox') for c in live['own_comments'])
    r = live['replies']
    assert r['per_run'] <= 20 and r['daily_cap'] <= 800 and r['gap_s'][0] >= 10, 'reply limits stay within a cautious range'
    assert 0 <= r.get('fresh_reserve', 0) <= r['daily_cap'] / 2 and 1 <= r.get('fresh_hours', 3) <= 6
    rounds = live['rounds']
    workflow = open(os.path.join(REPO, '.github', 'workflows', 'bot.yml'), encoding='utf-8').read()
    job_limit = int(workflow.split('timeout-minutes:')[1].split()[0])
    script = open(os.path.join(REPO, 'tools', 'run.sh'), encoding='utf-8').read()
    hard_stop = int(script.split('BOT_HARD_STOP_MIN:-')[1].split('}')[0])
    assert 'bash tools/run.sh' in workflow
    assert rounds['max_minutes'] + 20 <= hard_stop <= job_limit - 10, 'the bot stops by itself well before the script and GitHub would stop it'
    assert rounds['pause_s'][0] >= 120 and rounds['fresh_pause_s'] >= 180 and rounds['wait_for_post_minutes'] <= 30 and rounds['fresh_post_minutes'] <= 120
    hourly = 3600 / (r['per_run'] * sum(r['gap_s']) / 2 + sum(rounds['pause_s']) / 2) * r['per_run']
    assert hourly <= 100, 'at most about a hundred replies an hour (%d)' % hourly
    for q in queue:
        p = posts[q['id']]
        assert os.path.exists(os.path.join(REPO, p['video'])) and os.path.exists(os.path.join(REPO, p['cover'])), q['id']
        assert p['match'].lower() in p['caption'].lower() and len(p['caption']) <= 2200 and p.get('pinned')


@test
def late_run_still_posts_but_not_after_the_cutoff():
    e = Env()
    assert e.tick('2026-12-10 22:48') == 0
    assert len(posts_of(e.fake, 'media_publish')) == 1
    e2 = Env()
    assert e2.tick('2026-12-10 23:48') == 0
    assert not e2.fake.writes()
    e.close(), e2.close()


@test
def skips_the_day_when_something_was_posted_by_hand():
    e = Env()
    e.fake.add_media('a totally different post', ts('2026-12-10 13:00'))
    assert e.tick('2026-12-10 19:50') == 0
    assert not e.fake.writes() and e.state()['days']['2026-12-10']['skipped']
    assert e.tick('2026-12-11 19:50') == 0 and len(posts_of(e.fake, 'media_publish')) == 1
    e.close()


@test
def a_video_shared_by_hand_is_taken_over_not_reposted():
    e = Env()
    m = e.fake.add_media(e.posts['p37']['caption'] + ' (edited)', ts('2026-12-09 20:05'))
    assert e.tick('2026-12-10 19:50') == 0
    s = e.state()
    assert s['posts']['p37']['adopted'] and s['posts']['p37']['media_id'] == m['id']
    assert len(posts_of(e.fake, 'media_publish')) == 1 and e.fake.media[0]['caption'] == e.posts['p38']['caption'], 'the bot moved on to the next video'
    assert not m['comments'], 'no extra comments under a hand-made post'
    assert e.tick('2026-12-11 20:18') == 0          # 48 h after the hand-made post: the bot still reveals the answer
    assert [c['text'] for c in m['comments']] == [e.reveal['p37']]
    e.close()


@test
def answer_after_48h_exactly_once():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    e.tick('2026-12-12 19:18')                       # 47 h 18 min: too early
    assert e.reveal['p37'] not in [c['text'] for c in media['comments']]
    assert e.reveal['p37'] not in e.out and '#3' not in e.out, 'the answer never shows up in the log before the reveal'
    e.tick('2026-12-12 20:18')
    assert [c['text'] for c in media['comments']].count(e.reveal['p37']) == 1
    e.tick('2026-12-12 20:48'), e.tick('2026-12-13 09:18')
    assert [c['text'] for c in media['comments']].count(e.reveal['p37']) == 1
    e.close()


@test
def answer_is_not_repeated_when_the_owner_already_wrote_it():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    e.fake.add_comment(media, '✅ ANSWER: #3 my own words', username='shufflelab.games', ts=ts('2026-12-12 19:55'))
    e.tick('2026-12-12 20:18')
    assert e.reveal['p37'] not in [c['text'] for c in media['comments']] and e.state()['posts']['p37']['reveal']['by'] == 'el'
    e.close()


@test
def replies_are_limited_varied_and_leak_nothing():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    t0 = ts('2026-12-10 20:30')
    good = [e.fake.add_comment(media, text, 'user%d' % i, t0 + i) for i, text in enumerate(['3', '7', 'its 5', '#3!!', 'so cute 😍', '11', 'too easy', '2'])]
    skip = [e.fake.add_comment(media, 'check my page www.spam.com', 'spammer', t0), e.fake.add_comment(media, 'this is ai slop', 'hater', t0),
            e.fake.add_comment(media, '9', 'hidden_one', t0, hidden=True), e.fake.add_comment(media, '4', 'answered', t0, replies=[('shufflelab.games', 'hi')]),
            e.fake.add_comment(media, 'asdf qwer', 'unclear', t0)]
    e.tick('2026-12-10 20:48')
    first = posts_of(e.fake, 'replies')
    assert len(first) == 4, len(first)
    assert e.elapsed >= 3 * 25, 'there is a pause between replies'
    e.tick('2026-12-10 21:18')
    all_replies = posts_of(e.fake, 'replies')
    assert len(all_replies) == 8
    targets = [c[1].split('/')[1] for c in all_replies]
    assert sorted(targets) == sorted(c['id'] for c in good), 'only real viewer comments, each once'
    texts = [c[2]['message'] for c in all_replies]
    assert len(set(texts)) == len(texts), texts
    by_target = dict(zip(targets, texts))
    for c in good[:4] + [good[5], good[7]]:      # guesses, right (3, #3) and wrong: same neutral family, no number, no verdict
        t = by_target[c['id']]
        assert not any(ch.isdigit() for ch in t.replace('48h', '')), t
        assert not any(w in t.lower() for w in ('correct', 'got it', 'close', 'almost', 'nailed', 'right!', 'wrong')), t
    for c in skip:
        assert not [r for r in c['replies'] if r.get('text', '').startswith(tuple(texts))] or c['username'] == 'answered'
    e.tick('2026-12-10 21:48')
    assert len(posts_of(e.fake, 'replies')) == 8, 'nothing is answered twice'
    e.close()


@test
def big_grids_accept_guesses_up_to_their_size():
    from bot import textgen
    assert textgen.guesses('17') == [] and textgen.classify('17') is None, 'a 12-cell video ignores 17'
    assert textgen.guesses('17', 25) == [17]
    assert textgen.classify('#23!!', 25) == ('guess', 23)
    assert textgen.classify('i think 7', 25) == ('guess', 7)
    assert textgen.guesses('25 seconds', 25) == [] and textgen.guesses('26', 25) == [] and textgen.guesses('2025', 25) == []
    assert textgen.guesses('12 or 19', 25) == [12, 19]


@test
def after_the_reveal_guesses_get_a_verdict():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    e.tick('2026-12-12 20:18')
    right = e.fake.add_comment(media, '3', 'winner', ts('2026-12-12 20:30'))
    wrong = e.fake.add_comment(media, '8', 'unlucky', ts('2026-12-12 20:31'))
    asks = e.fake.add_comment(media, "what's the answer?", 'curious', ts('2026-12-12 20:32'))
    e.tick('2026-12-12 20:48')
    by = {c[1].split('/')[1]: c[2]['message'] for c in posts_of(e.fake, 'replies')}
    assert any(by[right['id']].startswith(o.format(n=3)) for o in textgen.POOLS['right'][0]), by[right['id']]
    assert any(by[wrong['id']].startswith(o.format(n=3)) for o in textgen.POOLS['wrong'][0]), by[wrong['id']]
    assert '#3' in by[asks['id']]
    e.close()


@test
def instagram_pushback_pauses_replies_but_not_posting():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    for i in range(6):
        e.fake.add_comment(media, str(i + 1), 'fan%d' % i, ts('2026-12-10 20:30') + i)
    e.fake.reply_fail = (400, 368)
    e.tick('2026-12-10 20:48')
    s = e.state()
    assert len(posts_of(e.fake, 'replies')) == 1 and s['reply_pause_until'] > ts('2026-12-11 06:00'), 'one refusal is enough to stop'
    assert any('yanıtlarını sınırladı' in i['title'] for i in e.fake.issues)
    e.fake.reply_fail = None
    e.tick('2026-12-10 21:18'), e.tick('2026-12-11 02:18')
    assert len(posts_of(e.fake, 'replies')) == 1, 'silent during the pause'
    e.tick('2026-12-11 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 2, 'posting is not affected'
    assert len(posts_of(e.fake, 'replies')) > 1, 'replies resume after the pause'
    e.close()


@test
def a_long_comment_list_is_worked_through_newest_first():
    e = Env(cfg={'replies': {'enabled': True, 'per_run': 10, 'gap_s': [5, 6], 'daily_cap': 500, 'max_media': 8, 'media_lookback_days': 7,
                             'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6}})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    made = [e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 20:05') + i) for i in range(130)]
    e.tick('2026-12-10 21:18')
    first = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert len(first) == 10 and set(first) == {c['id'] for c in made[-10:]}, 'the ten newest come first'
    for hhmm in ('21:33', '21:48', '22:03', '22:18', '22:33', '22:48', '23:03', '23:18', '23:33', '23:48', '00:03', '00:18'):
        e.tick('2026-12-1%s %s' % ('0' if hhmm > '20' else '1', hhmm))
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert len(done) == 130 and set(done) == {c['id'] for c in made}, 'everyone got exactly one reply (%d)' % len(done)
    texts = [c[2]['message'] for c in posts_of(e.fake, 'replies')]
    assert len(set(texts)) == len(texts), 'no sentence is used twice while fresh ones remain'
    e.close()


@test
def one_wake_up_answers_everyone_round_after_round():
    e = Env(cfg={'rounds': ROUNDS})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    made = [e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 21:40') + i) for i in range(11)]
    e.tick('2026-12-10 22:10')                      # the video is no longer fresh: only waiting comments keep the run going
    assert len(posts_of(e.fake, 'replies')) == 4 and e.next and 150 <= int(e.next) <= 240, e.next
    assert 'bir tur daha: yanıt bekleyen yorum var' in e.last
    before = len(posts_of(e.fake, 'replies'))
    n = e.run_rounds(e.ended + int(e.next))
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert n == 2 and len(done) == 11 and set(done) == {c['id'] for c in made}, (n, len(done) - before)
    assert e.next is None, 'nothing left: the run ends'
    assert e.run_rounds('2026-12-10 23:40') == 1 and len(posts_of(e.fake, 'replies')) == 11, 'a later wake-up with nothing to do is one short round'
    e.close()


@test
def a_fresh_video_is_watched_for_its_first_comments():
    e = Env(cfg={'rounds': ROUNDS, 'own_comments': [{'key': 'pinned', 'delay_s': 8}]})
    e.tick('2026-12-10 19:50')
    assert e.next == '240' and 'video yeni' in e.last, e.last
    media = e.fake.media[0]
    early = e.fake.add_comment(media, '7', 'early_bird', ts('2026-12-10 20:03'))
    late = None
    n, seen = 1, []
    while e.next:
        t = e.ended + int(e.next)
        if late is None and t >= ts('2026-12-10 21:20'):
            late = e.fake.add_comment(media, '2', 'slow_one', ts('2026-12-10 21:19'))
        e.tick(t, started='2026-12-10 19:50')
        n += 1
        seen.append(len(posts_of(e.fake, 'replies')))
    assert seen[0] == 1 and early['replies'], 'a comment made minutes after posting is answered in the very next round'
    assert late and late['replies'] and seen[-1] == 2, 'and one made 80 minutes in is answered too'
    assert ts('2026-12-10 21:30') <= e.ended <= ts('2026-12-10 21:35'), 'the run ends when the first 90 minutes are over'
    assert 22 <= n <= 26, n
    assert len(posts_of(e.fake, 'media_publish')) == 1
    e.close()


@test
def a_run_never_outlives_its_time_budget():
    e = Env(cfg={'rounds': ROUNDS})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    for i in range(30):
        e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 22:30') + i)
    e.tick('2026-12-10 23:00', started='2026-12-10 20:12')       # 168 minutes in: no room for another pause
    assert e.next is None and 'süresi doldu' in e.last, e.last
    assert len(posts_of(e.fake, 'replies')) == 4, 'the round itself still does its work'
    e.tick('2026-12-10 23:10')                                   # a fresh run starts with a fresh budget
    assert e.next is not None
    e.close()


@test
def no_extra_rounds_after_pushback_a_full_quota_or_when_switched_off():
    e = Env(cfg={'rounds': ROUNDS})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    for i in range(20):
        e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 22:30') + i)
    e.fake.usage = 85
    e.tick('2026-12-10 23:00')
    assert e.next is None and 'kotasının %85' in e.last, e.last
    e.fake.usage = 12
    e.tick('2026-12-10 23:20')
    assert e.next is not None and 'ek tur yok' not in e.last and 'kotası: %12 dolu' in e.last, e.last
    e.fake.usage = None
    e.fake.reply_fail = (400, 368)
    e.tick('2026-12-10 23:40')
    assert e.next is None and e.state()['reply_pause_until'] > 0, 'Instagram said stop: the run stops asking for more'
    e.close()
    e = Env()                                        # rounds switched off: the old one-round behaviour
    e.tick('2026-12-10 19:50')
    for i in range(20):
        e.fake.add_comment(e.fake.media[0], str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 20:30') + i)
    e.tick('2026-12-10 20:48')
    assert e.next is None and len(posts_of(e.fake, 'replies')) == 4
    e.close()


@test
def a_run_that_is_close_to_the_posting_time_stays_for_it():
    e = Env(cfg={'rounds': ROUNDS})
    e.tick('2026-12-10 19:10')
    assert e.next is None, 'too early: the run just ends'
    e.tick('2026-12-10 19:30')
    assert e.next == str(15 * 60 + 2) and 'paylaşım saati yaklaşıyor' in e.last, e.next
    assert not e.fake.writes()
    n = e.run_rounds(e.ended + int(e.next))
    assert len(posts_of(e.fake, 'media_publish')) == 1 and e.fake.media[0]['timestamp'] < ts('2026-12-10 20:01')
    assert n > 1, 'and then it watches the fresh video'
    e.tick('2026-12-11 19:30', 'dry')
    assert e.next is None, 'a trial run never asks for more'
    e.close()


@test
def a_slow_upload_or_a_network_failure_is_retried_within_the_run():
    e = Env(cfg={'rounds': ROUNDS})
    e.fake.ready_after = 30
    e.tick('2026-12-10 19:50')
    assert not posts_of(e.fake, 'media_publish') and e.next == '60' and 'video hâlâ işleniyor' in e.last, e.next
    e.fake.ready_after = 1
    e.tick(e.ended + 60, started='2026-12-10 19:50')
    assert len(posts_of(e.fake, 'media')) == 1 and len(posts_of(e.fake, 'media_publish')) == 1
    e.fake.broken = True
    e.tick('2026-12-11 19:50')
    assert e.next == '90 retry', e.next
    e.fake.broken = False
    e.tick(e.ended + 90, started='2026-12-11 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 2, 'the retry posts the video'
    e.token = 'IGAAwrongTOKEN000000000000000000009'
    e.tick('2026-12-12 12:00')
    assert e.next is None, 'a refused key is not something to retry'
    e.close()


STUB = '''import json, os, sys
n = int(os.environ['BOT_ROUND'])
plan = json.load(open('plan.json'))
step = plan[min(n, len(plan)) - 1]
with open(os.path.join('.state', 'state.json'), 'a') as f:
    f.write('round %d\\n' % n)
with open('seen', 'a') as f:
    f.write('%s %d %s\\n' % (sys.argv[1], n, os.environ['BOT_RUN_STARTED']))
if step.get('next') is not None:
    with open(os.environ['BOT_NEXT_FILE'], 'w') as f:
        f.write(step['next'])
sys.exit(step.get('rc', 0))
'''


def runner(plan, mode='tick', **env):
    """Run tools/run.sh with a stand-in for the bot. Returns (exit code, rounds done, commits saved, output)."""
    d = tempfile.mkdtemp(prefix='slbot-run-')
    git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'init.defaultBranch=main', '-c', 'advice.detachedHead=false']
    full = {k: v for k, v in os.environ.items() if not k.startswith('BOT_')}
    full.update({'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'})           # this machine's own git settings stay out of it
    try:
        subprocess.run(git + ['init', '-q', '--bare', os.path.join(d, 'origin.git')], check=True, env=full)
        subprocess.run(git + ['init', '-q', os.path.join(d, '.state')], check=True, env=full)
        open(os.path.join(d, '.state', 'state.json'), 'w').write('start\n')
        for cmd in (['add', '-A'], ['commit', '-q', '-m', 'first'], ['remote', 'add', 'origin', os.path.join(d, 'origin.git')], ['push', '-q', 'origin', 'HEAD:state']):
            subprocess.run(git + ['-C', os.path.join(d, '.state')] + cmd, check=True, env=full)
        open(os.path.join(d, 'stub.py'), 'w').write(STUB)
        json.dump(plan, open(os.path.join(d, 'plan.json'), 'w'))
        full.update({'MODE': mode, 'RUNNER_TEMP': d, 'BOT_PY': '%s %s' % (sys.executable, os.path.join(d, 'stub.py')), 'BOT_TEST_SLEEP': '0'})
        full.update({k: str(v) for k, v in env.items()})
        r = subprocess.run(['bash', os.path.join(REPO, 'tools', 'run.sh')], cwd=d, env=full, capture_output=True, text=True, timeout=120)
        rounds = len(open(os.path.join(d, 'seen')).read().splitlines())
        saved = int(subprocess.run(git + ['-C', os.path.join(d, 'origin.git'), 'rev-list', '--count', 'state'], capture_output=True, text=True, check=True, env=full).stdout) - 1
        starts = {line.split()[2] for line in open(os.path.join(d, 'seen')).read().splitlines()}
        assert len(starts) == 1, 'every round of a run is told the same starting time'
        assert not os.path.exists(os.path.join(d, 'shufflebot-next'))
        return r.returncode, rounds, saved, r.stdout + r.stderr
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def the_runner_script_repeats_saves_and_always_stops():
    assert runner([{'next': '200'}, {'next': '150\n'}, {}])[:3] == (0, 3, 3), 'three rounds, the records saved after each'
    assert runner([{'next': '90 retry'}])[:2] == (0, 4), 'a failing round is retried three times, not for ever'
    assert runner([{'next': '90 retry'}, {'next': '200'}, {'next': '90 retry'}, {'next': '90 retry'}, {'next': '90 retry'}, {'next': '90 retry'}])[1] == 6, \
        'a good round in between resets the count'
    for junk in ('abc', '99999', '1801', '0', '-5', '12 13', '12 13 14; rm -rf /', '$(touch pwned)', '5 retry now', '', '\n'):
        rc, rounds, saved, out = runner([{'next': junk}])
        assert (rc, rounds) == (0, 1), (junk, rc, rounds, out)
    assert runner([{'next': '007'}, {}])[1] == 2, 'leading zeros are just a number'
    assert runner([{'next': '200'}], mode='dry')[:3] == (0, 1, 0), 'a trial run is one round and saves nothing'
    assert runner([{'next': '200'}], mode='status')[1] == 1
    assert runner([{'next': '200', 'rc': 3}])[:2] == (3, 1), 'a crash ends the run and is reported'
    assert runner([{'next': '1'}], BOT_MAX_ROUNDS=5)[1] == 5
    assert runner([{'next': '120'}], BOT_HARD_STOP_MIN=1)[1] == 1, 'no pause that would cross the hard stop'


@test
def the_real_bot_under_the_runner_script_end_to_end():
    """No stand-ins: tools/run.sh starts the bot as GitHub would, on the real clock, against the fake server."""
    far = time.gmtime(time.time() + (OFF + 6) * 3600)                # a posting time six hours away: this test is about replies
    e = Env(cfg={'rounds': dict(ROUNDS, pause_s=[1, 1]), 'post_time': '%02d:%02d' % (far.tm_hour, far.tm_min),
                 'replies': {'enabled': True, 'per_run': 4, 'gap_s': [0.05, 0.1], 'daily_cap': 180, 'max_media': 8, 'media_lookback_days': 7,
                             'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6}})
    env = {k: v for k, v in os.environ.items() if not k.startswith('BOT_')}
    env.update({'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'PYTHONPATH': REPO, 'BOT_ROOT': e.dir, 'BOT_API_BASE': e.fake.url,
                'BOT_MEDIA_BASE': e.hosts, 'IG_TOKEN': e.token, 'BOT_KEY': e.key, 'GITHUB_API_URL': e.fake.url + '/gh', 'GITHUB_REPOSITORY': 'me/repo',
                'GITHUB_TOKEN': 'ghs_test', 'NO_PROXY': '127.0.0.1,localhost', 'no_proxy': '127.0.0.1,localhost', 'MODE': 'tick', 'RUNNER_TEMP': e.dir,
                'BOT_TEST_SLEEP': '0'})
    for k in ('HTTPS_PROXY', 'HTTP_PROXY', 'https_proxy', 'http_proxy'):
        env.pop(k, None)
    git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'init.defaultBranch=main']
    now = time.time()
    media = e.fake.add_media(e.posts['p37']['caption'], now - 3 * 3600)
    made = [e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, now - 600 + i) for i in range(11)]
    state_dir = os.path.join(e.dir, '.state')
    os.makedirs(state_dir)
    json.dump({'posts': {'p37': {'media_id': media['id'], 'posted_at': now - 3 * 3600, 'comments': {'pinned': '1'}}}}, open(os.path.join(state_dir, 'state.json'), 'w'))
    try:
        subprocess.run(git + ['init', '-q', '--bare', os.path.join(e.dir, 'origin.git')], check=True, env=env)
        subprocess.run(git + ['init', '-q', state_dir], check=True, env=env)
        for cmd in (['add', '-A'], ['commit', '-q', '-m', 'first'], ['remote', 'add', 'origin', os.path.join(e.dir, 'origin.git')], ['push', '-q', 'origin', 'HEAD:state']):
            subprocess.run(git + ['-C', state_dir] + cmd, check=True, env=env)
        r = subprocess.run(['bash', os.path.join(REPO, 'tools', 'run.sh')], cwd=e.dir, env=env, capture_output=True, text=True, timeout=180)
        out = r.stdout + r.stderr
        assert r.returncode == 0, out
        done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
        assert len(done) == 11 and set(done) == {c['id'] for c in made}, (len(done), out)
        assert out.count('hesap: @shufflelab.games') == 3 and out.count('bir tur daha: yanıt bekleyen yorum var') == 2, out
        saved = subprocess.run(git + ['-C', os.path.join(e.dir, 'origin.git'), 'show', 'state:state.json'], capture_output=True, text=True, check=True, env=env).stdout
        assert len(json.loads(saved)['replied']) == 11, 'the records on the state branch are complete'
        commits = int(subprocess.run(git + ['-C', os.path.join(e.dir, 'origin.git'), 'rev-list', '--count', 'state'], capture_output=True, text=True, check=True, env=env).stdout)
        assert commits == 4, 'saved after every round (%d)' % commits
        for secret in (IG_TOKEN, KEY, 'ghs_test') + tuple(e.reveal.values()):
            assert secret not in out and secret not in saved
        assert not posts_of(e.fake, 'media') and not e.fake.issues
    finally:
        e.close()


@test
def old_comments_and_the_daily_cap_are_respected():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    e.fake.add_comment(media, '5', 'old_timer', ts('2026-12-10 20:10'))
    e.tick('2026-12-13 21:18')                       # the comment is now older than 72 h
    assert not posts_of(e.fake, 'replies')
    e.fake.add_comment(media, '6', 'fresh', ts('2026-12-13 21:20'))
    s = e.state()
    s['reply_times'] = [ts('2026-12-13 21:00')] * 180
    store_path = os.path.join(e.dir, '.state', 'state.json')
    json.dump(s, open(store_path, 'w'))
    e.tick('2026-12-13 21:48')
    assert not posts_of(e.fake, 'replies'), 'daily cap reached'
    e.close()


@test
def the_first_round_of_a_run_counts_what_waits_and_what_was_missed():
    replies = {'enabled': True, 'per_run': 4, 'gap_s': [5, 6], 'daily_cap': 20, 'fresh_reserve': 8, 'fresh_hours': 3, 'max_media': 8,
               'media_lookback_days': 7, 'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 2, 'survey_pages': 40}
    e = Env(cfg={'replies': replies})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    for i in range(5):                                # nobody wakes the bot for days: these five get too old to answer
        e.fake.add_comment(media, str(i + 1), 'early%d' % i, ts('2026-12-10 21:00') + i)
    e.fake.add_comment(media, 'check my page www.spam.com', 'spammer', ts('2026-12-10 21:05'))
    made = [e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-14 13:00') + i) for i in range(130)]
    e.tick('2026-12-14 14:00', round=1)
    assert 'sayım p37 (Track the Sultan): 136 yorum okundu (Instagram toplamı 140, yanıtlar dahil), 130 yanıt bekliyor, 5 süresi geçtiği için yanıtsız' in e.last, e.last
    assert 'yanıt bekleyen yorum: 130' in e.last and 'en az' not in e.last
    assert e.state()['survey']['counts'] == {'p37': {'all': 136, 'waiting': 130, 'missed': 5, 'total': 140}}, 'the four extra are the bot\'s own comments'
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert done == [c['id'] for c in made[:-5:-1]], 'counting changes nothing about who is answered: the four newest'
    calls = len(e.fake.calls)
    e.tick('2026-12-14 14:10', round=2)               # a later round of the same run reads only what it needs
    assert 'sayım' not in e.last and 'yanıt bekleyen yorum: en az 12' in e.last, e.last
    assert len([c for c in e.fake.calls[calls:] if c[1].endswith('/comments')]) == 1
    assert len(posts_of(e.fake, 'replies')) == 8
    s = e.state()
    s['reply_times'] = s['reply_times'] + [ts('2026-12-14 14:05')] * 6      # the older videos' share of the day is now used up
    json.dump(s, open(os.path.join(e.dir, '.state', 'state.json'), 'w'))
    calls = len(e.fake.calls)
    e.fake.no_counts = True                           # Instagram refusing its own total must not disturb anything
    e.tick('2026-12-14 15:00', round=1)               # the next run still counts, but writes nothing
    assert 'sayım p37 (Track the Sultan): 136 yorum, 122 yanıt bekliyor, 5 süresi geçtiği için yanıtsız' in e.last, e.last
    assert 'yanıt bekleyen yorum: 122' in e.last and 'bunların 122 tanesi eski videoların bugünkü yanıt payı dolduğu için bekliyor' in e.last
    assert len(posts_of(e.fake, 'replies')) == 8 and e.next is None
    assert len([c for c in e.fake.calls[calls:] if c[1].endswith('/comments')]) == 3, 'all 136 comments were read, fifty at a time'
    e.fake.no_counts = False
    calls = len(e.fake.calls)
    e.tick('2026-12-14 15:10', round=2)
    assert not [c for c in e.fake.calls[calls:] if c[1].endswith('/comments')] and 'sayım' not in e.last
    e.tick('2026-12-14 15:20', 'dry')                 # a trial run counts too, and never records it
    assert 'sayım p37 (Track the Sultan): 136 yorum okundu (Instagram toplamı 148, yanıtlar dahil), 122 yanıt bekliyor' in e.last, e.last
    assert e.state()['survey']['at'] == ts('2026-12-14 15:00')
    for secret in (IG_TOKEN, KEY) + tuple(e.reveal.values()):
        assert secret not in e.out
    e.close()


@test
def a_comment_listed_twice_is_counted_and_answered_once():
    replies = {'enabled': True, 'per_run': 20, 'gap_s': [5, 6], 'daily_cap': 500, 'max_media': 8, 'media_lookback_days': 7,
               'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6, 'survey_pages': 40}
    e = Env(cfg={'replies': replies})
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    made = [e.fake.add_comment(media, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-10 21:00') + i) for i in range(120)]
    e.fake.page_overlap = 20                          # as if comments kept arriving while the list was being read
    e.tick('2026-12-10 21:30', round=1)
    assert 'sayım p37 (Track the Sultan): 120 yorum okundu' in e.last and 'yanıt bekleyen yorum: 120' in e.last, e.last
    e.tick('2026-12-10 21:40', round=2), e.tick('2026-12-10 21:50', round=3)
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert len(done) == 60 and len(set(done)) == 60, 'sixty replies, to sixty different comments'
    assert all(len(c['replies']) <= 1 for c in made)
    e.close()


@test
def the_new_video_is_answered_before_newer_comments_on_older_ones():
    replies = {'enabled': True, 'per_run': 4, 'gap_s': [5, 6], 'daily_cap': 500, 'fresh_reserve': 150, 'fresh_hours': 3, 'max_media': 8,
               'media_lookback_days': 7, 'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6, 'survey_pages': 12}
    e = Env(cfg={'replies': replies})
    e.tick('2026-12-10 19:50')
    e.tick('2026-12-11 19:50')                        # the second video goes out; yesterday's is still very busy
    new, old = e.fake.media[0], e.fake.media[1]
    mine = [e.fake.add_comment(new, str(i + 1), 'early%d' % i, ts('2026-12-11 20:02') + i) for i in range(3)]
    theirs = [e.fake.add_comment(old, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-11 20:09') + i) for i in range(20)]
    for first in (1, None):                           # in the round that counts everything and in an ordinary one
        e.tick('2026-12-11 20:10' if first else '2026-12-11 20:20', round=first)
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert done[:3] == [c['id'] for c in reversed(mine)], 'the three under the new video come first, although the others are newer'
    assert done[3:] == [c['id'] for c in theirs[:-6:-1]], 'then the older video, newest first'
    late = e.fake.add_comment(new, '9', 'late', ts('2026-12-11 23:30'))
    newer = e.fake.add_comment(old, '4', 'newest', ts('2026-12-11 23:40'))
    e.tick('2026-12-11 23:45')                        # three hours on, the new video is one of the others: plain newest first
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert done[8:10] == [newer['id'], late['id']], done[8:]
    e.close()


@test
def part_of_the_daily_allowance_is_kept_for_the_fresh_video():
    e = Env(cfg={'replies': {'enabled': True, 'per_run': 4, 'gap_s': [5, 6], 'daily_cap': 20, 'fresh_reserve': 8, 'fresh_hours': 3, 'max_media': 8,
                             'media_lookback_days': 7, 'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6}})
    e.tick('2026-12-10 19:50')
    old = e.fake.media[0]
    for i in range(30):
        e.fake.add_comment(old, str(i % 12 + 1), 'fan%d' % i, ts('2026-12-11 13:30') + i)
    s = e.state()
    s['reply_times'] = [ts('2026-12-11 13:00')] * 10
    json.dump(s, open(os.path.join(e.dir, '.state', 'state.json'), 'w'))
    e.tick('2026-12-11 14:00')
    assert len(posts_of(e.fake, 'replies')) == 2, 'yesterday\'s video may use 12 of the 20: two are left'
    assert 'yeni videonun ilk saatlerine ayrılı' in e.last and e.next is None, e.last
    calls = len(e.fake.calls)
    e.tick('2026-12-11 14:30')
    assert len(posts_of(e.fake, 'replies')) == 2 and 'kalan 8 yanıt yeni videonun ilk saatlerine ayrılı' in e.last, e.last
    assert not [c for c in e.fake.calls[calls:] if c[1].endswith('/comments')], 'and its comments are not even read again'
    e.tick('2026-12-11 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 2
    assert len(posts_of(e.fake, 'replies')) == 2, 'the kept part is not spent on the old video while the new one has no comments yet'
    fresh = e.fake.media[0]
    mine = [e.fake.add_comment(fresh, str(i + 1), 'new%d' % i, ts('2026-12-11 20:05') + i) for i in range(11)]
    e.tick('2026-12-11 20:18'), e.tick('2026-12-11 20:48'), e.tick('2026-12-11 21:18')
    done = [c[1].split('/')[1] for c in posts_of(e.fake, 'replies')]
    assert len(done) == 10 and set(done[2:]) <= {c['id'] for c in mine}, 'all eight kept replies go to the new video; the cap of 20 still holds'
    e.close()
    e = Env(cfg={'rounds': ROUNDS, 'replies': {'enabled': True, 'per_run': 4, 'gap_s': [5, 6], 'daily_cap': 20, 'fresh_reserve': 8, 'fresh_hours': 3,
                 'max_media': 8, 'media_lookback_days': 7, 'comment_max_age_hours': 72, 'follow_cta_ratio': 0.8, 'scan_pages': 6}})
    e.tick('2026-12-10 19:50')                       # with rounds on: a run stops asking for more once only kept-back comments remain
    for i in range(30):
        e.fake.add_comment(e.fake.media[0], str(i % 12 + 1), 'fan%d' % i, ts('2026-12-11 13:30') + i)
    n = e.run_rounds('2026-12-11 14:00')
    assert len(posts_of(e.fake, 'replies')) == 12 and n == 3, (len(posts_of(e.fake, 'replies')), n)
    e.close()


@test
def falls_back_to_another_host_and_alerts_when_all_fail():
    e = Env()
    e.hosts = 'a=%s/files/a,b=%s/files/b' % (e.fake.url, e.fake.url)
    e.fake.fail_marker = {'/files/a/'}
    e.tick('2026-12-10 19:50')
    made = posts_of(e.fake, 'media')
    assert len(made) == 2 and '/files/a/' in made[0][2]['video_url'] and '/files/b/' in made[1][2]['video_url']
    assert len(posts_of(e.fake, 'media_publish')) == 1 and not e.fake.issues
    e.fake.fail_marker = {'/files/a/', '/files/b/'}
    e.tick('2026-12-11 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 1 and len(e.fake.issues) == 1 and 'p38' in e.fake.issues[0]['title'], e.fake.issues
    e.tick('2026-12-11 20:18'), e.tick('2026-12-11 20:48'), e.tick('2026-12-11 21:18')
    assert len(posts_of(e.fake, 'media')) == 2 + 2 + 2, 'two attempts per day, then it waits for tomorrow'
    assert len(e.fake.issues) == 1
    e.fake.fail_marker = set()
    e.tick('2026-12-12 19:50')
    assert e.state()['posts']['p38']['media_id'] and e.fake.issues[0]['state'] == 'closed'
    e.close()


@test
def unreachable_file_host_is_skipped_without_bothering_instagram():
    e = Env()
    e.hosts = 'a=%s/files/a,b=%s/files/b' % (e.fake.url, e.fake.url)
    e.fake.down = {'a'}
    e.tick('2026-12-10 19:50')
    made = posts_of(e.fake, 'media')
    assert len(made) == 1 and '/files/b/' in made[0][2]['video_url']
    e.close()


@test
def a_lost_publish_answer_does_not_cause_a_double_post():
    e = Env()
    e.fake.publish_lost = True
    e.tick('2026-12-10 19:50')
    assert len(e.fake.media) == 1 and e.state()['pending'], 'published, but the bot could not know'
    e.tick('2026-12-10 20:18')
    s = e.state()
    assert len(e.fake.media) == 1 and len(posts_of(e.fake, 'media_publish')) == 1, 'not published again'
    assert s['posts']['p37']['media_id'] == e.fake.media[0]['id'] and not s['posts']['p37'].get('adopted') and s['pending'] is None
    assert [c['text'] for c in reversed(e.fake.media[0]['comments'])] == [e.posts['p37'][k] for k in ('pinned', 'ytinv', 'roblox')]
    e.close()


@test
def slow_processing_is_picked_up_by_the_next_run():
    e = Env()
    e.fake.ready_after = 30
    e.tick('2026-12-10 19:50')
    assert not posts_of(e.fake, 'media_publish') and e.state()['pending']['pid'] == 'p37'
    e.fake.ready_after = 1
    e.tick('2026-12-10 20:18')
    assert len(posts_of(e.fake, 'media')) == 1 and len(posts_of(e.fake, 'media_publish')) == 1
    e.close()


@test
def interrupted_comments_are_completed_without_duplicates():
    e = Env()
    e.tick('2026-12-10 19:50')
    media = e.fake.media[0]
    s = e.state()
    del s['posts']['p37']['comments']['ytinv'], s['posts']['p37']['comments']['roblox']     # as if the run died after the first comment
    media['comments'] = [c for c in media['comments'] if c['text'] != e.posts['p37']['roblox']]
    json.dump(s, open(os.path.join(e.dir, '.state', 'state.json'), 'w'))
    e.tick('2026-12-10 20:18')
    texts = [c['text'] for c in media['comments']]
    assert all(texts.count(e.posts['p37'][k]) == 1 for k in ('pinned', 'ytinv', 'roblox')), texts
    e.close()


@test
def bad_token_raises_one_alert_and_recovers():
    e = Env()
    e.fake.tokens.clear()
    assert e.tick('2026-12-10 19:50') == 0 and e.tick('2026-12-10 20:18') == 0
    assert len(e.fake.issues) == 1 and 'anahtar' in e.fake.issues[0]['title'].lower() and not e.fake.writes()
    e.fake.tokens[IG_TOKEN] = 'ig'
    e.tick('2026-12-10 20:48')
    assert e.fake.issues[0]['state'] == 'closed' and len(posts_of(e.fake, 'media_publish')) == 1
    e.close()


@test
def token_is_refreshed_weekly_and_kept_sealed():
    e = Env()
    new = 'IGAArefreshedTOKEN999999999999999999'
    e.fake.refresh_to = new
    e.tick('2026-12-10 12:18')
    e.tick('2026-12-14 12:18')
    assert not [c for c in e.fake.calls if c[1] == '/refresh_access_token'], 'not before a week'
    e.tick('2026-12-17 12:48')
    assert len([c for c in e.fake.calls if c[1] == '/refresh_access_token']) == 1
    raw = open(os.path.join(e.dir, '.state', 'state.json')).read()
    assert new not in raw and IG_TOKEN not in raw and e.state()['token']['enc'].startswith('v1.')
    n = len(e.fake.calls)
    e.tick('2026-12-17 13:18')
    assert {c[3] for c in e.fake.calls[n:]} == {new}, 'the refreshed token is the one in use'
    assert len([c for c in e.fake.calls if c[1] == '/refresh_access_token']) == 1
    assert new not in e.out and IG_TOKEN not in e.out and KEY not in e.out
    other = 'IGAAbrandNEWsecret77777777777777777'       # the owner pastes a new token into the secret
    e.fake.tokens[other] = 'ig'
    e.token = other
    n = len(e.fake.calls)
    e.tick('2026-12-18 13:18')
    assert {c[3] for c in e.fake.calls[n:]} == {other} and 'enc' not in e.state()['token']
    e.close()


@test
def unified_login_tokens_use_the_facebook_host_layout():
    e = Env(token=FB_TOKEN)
    e.tick('2026-12-10 19:50')
    paths = [c[1] for c in e.fake.calls]
    uid = e.fake.account['user_id']
    assert '/me/assigned_instagram_accounts' in paths and '/%s/media' % uid in paths and '/%s/media_publish' % uid in paths
    assert not [p for p in paths if p.startswith('/me/media') or p == '/refresh_access_token'], paths
    assert len(e.fake.media) == 1 and e.state()['ig']['api'] == 'fb' and 'instagram_content_publish' in e.state()['token']['scopes']
    e.fake.fb_expires_at = int(ts('2026-12-16 12:00'))
    e.tick('2026-12-11 21:48'), e.tick('2026-12-12 22:18')
    assert [i for i in e.fake.issues if 'süresi' in i['title']], 'warns before a token with an end date runs out'
    e.close()


@test
def paused_means_silent():
    e = Env(cfg={'paused': True})
    assert e.tick('2026-12-10 19:50') == 0 and not e.fake.calls
    e2 = Env()
    open(os.path.join(e2.dir, 'PAUSE'), 'w').close()
    assert e2.tick('2026-12-10 19:50') == 0 and not e2.fake.calls
    os.remove(os.path.join(e2.dir, 'PAUSE'))
    assert e2.tick('2026-12-10 20:18') == 0 and len(posts_of(e2.fake, 'media_publish')) == 1
    e.close(), e2.close()


@test
def queue_alerts_and_pinned_dates():
    e = Env(queue=[{'id': 'p37'}, {'id': 'p38'}, {'id': 'p39', 'date': '2026-12-10'}, {'id': 'p40'}, {'id': 'p41'}])
    e.tick('2026-12-10 19:50')
    assert e.state()['days']['2026-12-10']['posted'] == 'p39', 'the video pinned to today goes first'
    assert not e.fake.issues
    e.tick('2026-12-11 19:50')
    assert e.state()['days']['2026-12-11']['posted'] == 'p37'
    assert len(e.fake.issues) == 1 and '3 video' in e.fake.issues[0]['title']
    for day in ('12', '13', '14'):
        e.tick('2026-12-%s 19:50' % day)
    titles = [i['title'] for i in e.fake.issues]
    assert any('Kuyruk bitti' in t for t in titles), titles
    assert len(posts_of(e.fake, 'media_publish')) == 5
    e.tick('2026-12-15 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 5
    e.close()


@test
def wrong_bot_key_blocks_only_the_answers():
    e = Env()
    e.key = 'cd' * 32
    e.tick('2026-12-10 19:50')
    assert len(posts_of(e.fake, 'media_publish')) == 1
    first = e.fake.media[0]
    e.tick('2026-12-12 20:18')
    assert any('BOT_KEY' in i['title'] for i in e.fake.issues) and len(first['comments']) == 3
    assert len(posts_of(e.fake, 'media_publish')) == 2, 'posting carries on without the key'
    e.key = KEY
    e.tick('2026-12-12 20:48')
    assert e.reveal['p37'] in [c['text'] for c in first['comments']]
    assert [i for i in e.fake.issues if 'BOT_KEY' in i['title']][0]['state'] == 'closed'
    e.close()


@test
def secrets_never_reach_the_log_or_the_state_file():
    e = Env()
    e.tick('2026-12-10 12:00', 'dry'), e.tick('2026-12-10 12:00', 'status'), e.tick('2026-12-10 19:50'), e.tick('2026-12-11 19:50')
    raw = open(os.path.join(e.dir, '.state', 'state.json')).read()
    for secret in (IG_TOKEN, KEY, 'ghs_test') + tuple(e.reveal.values()):
        assert secret not in e.out, 'leaked into the log'
        assert secret not in raw, 'leaked into the state file'
    e.close()


if __name__ == '__main__':
    failed = 0
    only = sys.argv[1:]
    for fn in TESTS:
        if only and fn.__name__ not in only:
            continue
        try:
            fn()
            print('ok    ', fn.__name__)
        except Exception as exc:
            failed += 1
            import traceback
            print('FAILED', fn.__name__, '->', type(exc).__name__, str(exc)[:600])
            traceback.print_exc(limit=3)
    print('\n%d of %d tests passed' % (len([t for t in TESTS if not only or t.__name__ in only]) - failed, len([t for t in TESTS if not only or t.__name__ in only])))
    sys.exit(1 if failed else 0)
