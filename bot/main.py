"""Entry point.  python3 -m bot.main tick | dry | status

tick    one normal round. On GitHub Actions tools/run.sh calls this, saves the records, and calls it again
        for as long as the bot asks for another round (see another_round), so one wake-up finishes the work.
dry     reads everything, changes nothing, and says what a tick would do
status  shows the queue from the files alone
"""
import json
import os
import random
import sys
import traceback

from . import alerts, crypto, engage, posting, store, textgen, tokens, util
from .api import ApiError, Client


class Ctx:
    def __init__(self, mode):
        self.mode = mode
        self.dry = mode == 'dry'
        self.cfg = util.load_json(util.path('config.json'))
        util.LOG_OFFSET = self.cfg.get('tz_offset_hours', 0)
        self.queue = util.load_json(util.path('queue.json'), [])
        self.posts = util.load_json(util.path('posts.json'), {})
        self.state = store.load()
        self.client = None
        seed = os.environ.get('BOT_SEED')
        self.rng = random.Random(int(seed)) if seed else random.Random()
        self._answers = False
        self.reply_round = {'sent': 0, 'left': 0, 'open': False}     # filled in by engage.replies
        self.offline = False                                         # Instagram could not be reached at all

    def save(self):
        if not self.dry:
            store.save(self.state)

    def answers(self):
        """pid -> {n, reveal}; None (with an alert) when BOT_KEY cannot open the file."""
        if self._answers is False:
            try:
                with open(util.path('secrets.enc'), encoding='utf-8') as f:
                    self._answers = json.loads(crypto.unseal(os.environ.get('BOT_KEY', ''), f.read()).decode('utf-8'))
                alerts.clear(self, 'bot_key')
            except (OSError, ValueError, crypto.BadKey) as e:
                self._answers = None
                alerts.raise_alert(self, 'bot_key', 'Cevap dosyası açılamıyor (BOT_KEY)',
                                   'Bot cevapların durduğu `secrets.enc` dosyasını açamadı: %s\n\nDepodaki **BOT_KEY** gizli değişkeni kurulumda '
                                   'verilen kodla aynı olmalı. Düzelene kadar cevap yorumları atılmaz; paylaşımlar devam eder.' % e)
        return self._answers


def paused(ctx):
    return bool(ctx.cfg.get('paused')) or os.path.exists(util.path('PAUSE'))


def show_status(ctx):
    cfg, state = ctx.cfg, ctx.state
    off = cfg['tz_offset_hours']
    left = posting.remaining(ctx)
    util.log('durum: %s | paylaşım saati %s | kuyrukta %d video' % ('DURAKLATILDI' if paused(ctx) else 'açık', cfg['post_time'], len(left)))
    for q in ctx.queue:
        pid = q['id']
        rec = state['posts'].get(pid) or {}
        title = (ctx.posts.get(pid) or {}).get('title') or '?'
        if rec.get('media_id'):
            what = 'paylaşıldı %s%s%s' % (util.stamp(rec['posted_at'], off), ', cevap atıldı' if rec.get('reveal') else '', ' (elle)' if rec.get('adopted') else '')
        else:
            what = 'sırada' + (' (%s günü)' % q['date'] if q.get('date') else '')
        util.log('  %-4s %-24s %s' % (pid, title, what))
    if state.get('pending'):
        util.log('  işlenmekte olan yükleme: %s' % state['pending'].get('pid'))


def connect(ctx):
    """Log in. Returns None (after alerting) when the bot cannot work at all."""
    state, now = ctx.state, util.now()
    secret = os.environ.get('IG_TOKEN', '').strip()
    util.protect(secret)
    util.protect(os.environ.get('BOT_KEY', '').strip())
    if not secret:
        alerts.raise_alert(ctx, 'no_token', 'Instagram anahtarı eklenmemiş',
                           'Depoda **IG_TOKEN** adında bir gizli değişken yok (Settings → Secrets and variables → Actions).')
        return None
    alerts.clear(ctx, 'no_token')
    token, source = tokens.current(state, secret)
    client = ctx.client = Client(ctx.cfg, token)
    err = None
    try:
        me = client.whoami()
    except ApiError as e:
        me, err = None, e
        if e.auth and source != 'secret':      # the refreshed copy stopped working: go back to the secret
            state['token'] = {}
            client.token, source = secret, 'secret'
            try:
                me, err = client.whoami(), None
            except ApiError as e2:
                err = e2
    if me is None:
        if err.auth:
            alerts.raise_alert(ctx, 'token', 'Instagram anahtarı geçersiz',
                               'Instagram anahtarı kabul edilmedi (%s).\n\nMeta panelinden yeni bir anahtar üretip depodaki **IG_TOKEN** gizli değişkenini '
                               'güncelle. Anahtarı başka hiçbir yere yazma.' % err.message)
        else:
            ctx.offline = True
            state['fails'] = state.get('fails', 0) + 1
            util.log('Instagram\'a bağlanılamadı:', err)
            if state['fails'] >= 6:
                alerts.raise_alert(ctx, 'down', 'Bot Instagram\'a bağlanamıyor', 'Art arda %d çalışmada Instagram\'a ulaşılamadı. Son hata: %s' % (state['fails'], err))
        ctx.save()
        return None
    state['fails'] = 0
    for key in ('token', 'down'):
        alerts.clear(ctx, key)
    state['ig'] = {'id': client.ig_id, 'username': client.username, 'api': client.flavor}
    state['token'].setdefault('first_seen', now)
    util.log('hesap: @%s (%s anahtarı, %s)' % (client.username, source, 'Instagram Login' if client.flavor == 'ig' else 'Unified/Facebook Login'))
    return client, secret


def keep_token_fresh(ctx, secret):
    cfg, state, client, now = ctx.cfg, ctx.state, ctx.client, util.now()
    if client.flavor == 'ig':
        if tokens.refresh_due(state, cfg, now):
            if ctx.dry:
                util.log('(deneme) anahtar yenilenecekti')
            else:
                try:
                    tokens.refresh(client, state, secret, now)
                    state['token']['refresh_fails'] = 0
                    util.log('anahtar yenilendi, yaklaşık %d gün geçerli' % round(tokens.days_left(state, now) or 60))
                    alerts.clear(ctx, 'refresh')
                except ApiError as e:
                    util.log('anahtar yenilenemedi:', e)
                    fails = state['token']['refresh_fails'] = state['token'].get('refresh_fails', 0) + 1
                    if fails >= 6:
                        alerts.raise_alert(ctx, 'refresh', 'Instagram anahtarı yenilenemiyor',
                                           'Bot anahtarı %d kez yenilemeyi denedi, olmadı (%s). Anahtar çalışmaya devam ediyor ama süresi dolunca duracak; '
                                           'Meta panelinden yeni bir anahtar üretip **IG_TOKEN** gizli değişkenini güncellemek en sağlamı.' % (fails, e.message))
    else:
        t = state['token']
        if now - t.get('checked_at', 0) > 86400:
            info = client.token_info()
            t['checked_at'] = now
            if info is not None:
                exp = int(info.get('expires_at') or 0)
                t['expires_at'] = exp or None
                t['scopes'] = sorted(info.get('scopes') or [])
    left = tokens.days_left(state, now)
    if left is not None and left < 8:
        alerts.raise_alert(ctx, 'expiring', 'Instagram anahtarının süresi dolmak üzere',
                           'Anahtarın yaklaşık %d gün ömrü kaldı. Meta panelinden yeni bir anahtar üretip depodaki **IG_TOKEN** gizli değişkenini güncelle.' % max(0, round(left)))
    elif left is None or left > 12:
        alerts.clear(ctx, 'expiring')
    ctx.save()


def housekeeping(ctx):
    cfg, state = ctx.cfg, ctx.state
    left = posting.remaining(ctx)
    if not left:
        alerts.raise_alert(ctx, 'queue_empty', 'Kuyruk bitti, paylaşılacak video kalmadı', 'Bot paylaşacak video bulamıyor. Yeni videolar eklenince kendiliğinden devam eder.')
    elif len(left) <= cfg['queue_low_alert']:
        alerts.clear(ctx, 'queue_empty')
        alerts.raise_alert(ctx, 'queue_low', 'Kuyrukta %d video kaldı' % len(left), 'Kuyrukta %d video kaldı. Yeni videolar eklenmezse bot %d gün sonra durur.' % (len(left), len(left)))
    else:
        alerts.clear(ctx, 'queue_empty')
        alerts.clear(ctx, 'queue_low')
    store.prune(state, util.now())


def preview(ctx, media):
    """dry mode: say what today looks like, and check that every queued video is usable."""
    cfg, state = ctx.cfg, ctx.state
    now, off = util.now(), cfg['tz_offset_hours']
    today, post_ts, start, end = posting.window(cfg, now)
    problems = 0
    d = state['days'].get(today) or {}
    item = posting.next_item(ctx, today)
    if d.get('posted'):
        util.log('bugün zaten paylaşıldı: %s' % d['posted'])
    elif not item:
        util.log('SORUN: kuyrukta paylaşılacak video yok')
        problems += 1
    else:
        post = ctx.posts.get(item['id']) or {}
        util.log('sıradaki video: %s (%s), paylaşım saati %s%s' % (post.get('title'), item['id'], cfg['post_time'], ' (bugün için saat geçti, yarın)' if now > end else ''))
    left = posting.remaining(ctx)
    util.log('kuyruk: %d video' % len(left))
    for q in left:
        pid = q['id']
        post = ctx.posts.get(pid)
        if not post:
            util.log('  SORUN %s: posts.json içinde yok' % pid)
            problems += 1
            continue
        notes = []
        if not os.path.exists(util.path(post['video'])):
            notes.append('video dosyası yok')
        if len(post.get('caption') or '') > 2200 or (post.get('caption') or '').count('#') > 30:
            notes.append('açıklama Instagram sınırını aşıyor')
        if not post.get('match'):
            notes.append('eşleşme satırı yok')
        problems += len(notes)
        util.log('  %-4s %-24s %s' % (pid, post.get('title'), 'SORUN: ' + ', '.join(notes) if notes else 'tamam'))
    if item and ctx.posts.get(item['id']):
        util.log('video adresleri (%s):' % item['id'])
        host, why = posting.pick_host(ctx, ctx.posts[item['id']], [], verbose=True)
        if host:
            util.log('   kullanılacak: %s%s' % (host[0], '' if host[2] else ' (kapak adresine ulaşılamadı, kapaksız paylaşılır)'))
        else:
            util.log('SORUN: video hiçbir adresten indirilemiyor (%s)' % why)
            problems += 1
    answers = ctx.answers()
    if answers is None:
        util.log('SORUN: cevap dosyası açılamadı (BOT_KEY eksik ya da yanlış)')
        problems += 1
    else:
        missing = [q['id'] for q in left if not (answers.get(q['id']) or {}).get('reveal')]
        util.log('cevaplar: %d/%d videonun cevabı hazır%s' % (len(left) - len(missing), len(left), '' if not missing else ' (eksik: %s)' % ', '.join(missing)))
        problems += len(missing)
    scopes = state['token'].get('scopes')
    if scopes:
        need = [s for s in ('instagram_content_publish', 'instagram_manage_comments') if s not in scopes]
        if need:
            util.log('SORUN: anahtarda şu izinler yok: %s' % ', '.join(need))
            problems += 1
        else:
            util.log('anahtar izinleri: paylaşım ve yorum izinleri tamam')
    left_days = tokens.days_left(state, now)
    util.log('anahtar süresi: %s' % ('süresiz ya da bilinmiyor' if left_days is None else 'yaklaşık %d gün' % round(left_days)))
    return problems


def another_round(ctx):
    """(seconds to wait, why) when this run should do one more round, None when it is finished.

    The wake-ups from outside can be hours apart, so a run does not stop after ten replies:
    it carries on while comments are waiting, while a fresh video is collecting its first comments,
    while an upload is still being processed, and across the last minutes before the posting time."""
    r = ctx.cfg.get('rounds') or {}
    if not r.get('enabled'):
        return None
    cfg, state, now = ctx.cfg, ctx.state, util.now()
    if state.get('pending'):
        return 60, 'video hâlâ işleniyor'
    today, post_ts, start, end = posting.window(cfg, now)
    d = state['days'].get(today) or {}
    if (0 < start - now <= r.get('wait_for_post_minutes', 0) * 60 and not (d.get('posted') or d.get('skipped'))
            and posting.next_item(ctx, today)):
        return start - now + 2, 'paylaşım saati yaklaşıyor'
    rr = ctx.reply_round
    if not rr['open']:
        return None
    if ctx.client is not None and ctx.client.usage >= r.get('max_api_usage', 70):
        util.log('Instagram çağrı kotasının %%%d\'i dolmuş, bu çalışmada ek tur yok' % ctx.client.usage)
        return None
    if rr['sent'] and rr['left']:
        return ctx.rng.uniform(*r['pause_s']), 'yanıt bekleyen yorum var'
    newest = max([rec['posted_at'] for rec in state['posts'].values() if rec.get('media_id')] or [0])
    if now - newest <= r.get('fresh_post_minutes', 0) * 60:
        return r['fresh_pause_s'], 'video yeni, yorumlar geliyor'
    return None


def plan_round(ctx, retry=None):
    """Tell tools/run.sh (through the file named in BOT_NEXT_FILE) whether to call us again, and when."""
    path = os.environ.get('BOT_NEXT_FILE')
    r = ctx.cfg.get('rounds') or {}
    if not path or ctx.mode != 'tick' or not r.get('enabled'):
        return
    plan = retry or another_round(ctx)
    if not plan:
        return
    wait, why = max(1, int(round(plan[0]))), plan[1]
    began = float(os.environ.get('BOT_RUN_STARTED') or 0) or util.now()
    if util.now() + wait - began > r.get('max_minutes', 0) * 60:
        util.log('bu çalışmanın süresi doldu (%s); kalan iş sonraki çalışmada' % why)
        return
    with open(path, 'w', encoding='utf-8') as f:
        f.write('%d%s\n' % (wait, ' retry' if retry else ''))
    util.log('%d sn sonra bir tur daha: %s' % (wait, why))


RETRY = (90, 'Instagram\'a ulaşılamadı, yeniden denenecek')


def run(mode):
    ctx = Ctx(mode)
    if mode == 'status':
        show_status(ctx)
        return 0
    if paused(ctx) and not ctx.dry:
        util.log('bot duraklatılmış (config.json içinde "paused": true ya da PAUSE dosyası); hiçbir şey yapılmadı')
        return 0
    if ctx.dry:
        util.log('DENEME ÇALIŞTIRMASI: hiçbir şey paylaşılmaz, yazılmaz, değiştirilmez%s' % (' (bot şu an duraklatılmış)' if paused(ctx) else ''))
    try:
        conn = connect(ctx)
        if conn is None:
            if ctx.offline:
                plan_round(ctx, RETRY)
            return 2 if ctx.dry else 0
        client, secret = conn
        keep_token_fresh(ctx, secret)
        media = client.recent_media(25)
        posting.adopt(ctx, media)
        problems = 0
        if ctx.dry:
            problems = preview(ctx, media)
        else:
            posting.run(ctx, media)
            engage.finish_own_comments(ctx)
        engage.reveals(ctx)
        engage.replies(ctx)
        housekeeping(ctx)
        ctx.save()
        if client.usage >= 10:
            util.log('Instagram çağrı kotası: %%%d dolu' % client.usage)
        if ctx.dry:
            util.log('DENEME BİTTİ: %s' % ('sorun yok, bot açılabilir' if not problems else '%d sorun var, yukarıda SORUN yazan satırlara bak' % problems))
            return 1 if problems else 0
        plan_round(ctx)
        return 0
    except ApiError as e:
        if e.auth:
            alerts.raise_alert(ctx, 'token', 'Instagram anahtarı geçersiz',
                               'Instagram anahtarı çalışma sırasında reddedildi (%s). Meta panelinden yeni anahtar üretip **IG_TOKEN** gizli değişkenini güncelle.' % e.message)
        util.log('Instagram hatası, çalışma yarıda kesildi:', e)
        ctx.save()
        if not e.auth and not e.rate:
            plan_round(ctx, RETRY)
        return 2 if ctx.dry else 0
    except Exception:
        util.log('beklenmeyen hata:\n' + traceback.format_exc())
        ctx.save()
        return 3


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    mode = (args[0] if args else os.environ.get('MODE') or 'tick').strip() or 'tick'
    if mode not in ('tick', 'dry', 'status'):
        print('kullanım: python3 -m bot.main tick|dry|status')
        return 64
    return run(mode)


if __name__ == '__main__':
    sys.exit(main())
