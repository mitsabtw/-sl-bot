"""The daily post: pick the next video, give Instagram a public address for it, wait while it is processed, publish."""
import os
import urllib.error
import urllib.request

from . import alerts, engage, util
from .api import ApiError

FINAL = ('FINISHED', 'PUBLISHED', 'ERROR', 'EXPIRED')


def window(cfg, now):
    """(local day, post time, earliest start, latest start) for the day `now` falls in."""
    off = cfg['tz_offset_hours']
    lt = util.local(now, off)
    hh, mm = (int(x) for x in cfg['post_time'].split(':'))
    post_ts = now + (lt.replace(hour=hh, minute=mm, second=0, microsecond=0) - lt).total_seconds()
    return util.day(now, off), post_ts, post_ts - cfg['post_lead_min'] * 60, post_ts + cfg['post_max_late_hours'] * 3600


def posted(state, pid):
    return bool((state['posts'].get(pid) or {}).get('media_id'))


def remaining(ctx):
    return [q for q in ctx.queue if not posted(ctx.state, q['id']) and not q.get('skip')]


def next_item(ctx, today):
    left = remaining(ctx)
    for q in left:                       # a video pinned to today goes first
        if q.get('date') == today:
            return q
    for q in left:
        if q.get('date') and q['date'] > today:
            continue                     # waiting for its own day
        return q
    return None


def media_urls(ctx, rel):
    """Public addresses of a repository file, best host first."""
    base = os.environ.get('BOT_MEDIA_BASE')          # tests: name=url,name=url
    if base:
        return [(part.split('=', 1)[0], part.split('=', 1)[1].rstrip('/') + '/' + rel) for part in base.split(',')]
    repo = os.environ.get('GITHUB_REPOSITORY') or ctx.cfg.get('repository') or ''
    sha = os.environ.get('GITHUB_SHA') or 'main'
    if '/' not in repo:
        return []
    owner, name = repo.split('/', 1)
    site_rel = rel[len('docs/'):] if rel.startswith('docs/') else None
    out = []
    for host in ctx.cfg['media_hosts']:
        if host == 'pages' and site_rel:
            out.append(('pages', 'https://%s.github.io/%s/%s' % (owner.lower(), name, site_rel)))
        elif host == 'jsdelivr':
            out.append(('jsdelivr', 'https://cdn.jsdelivr.net/gh/%s/%s@%s/%s' % (owner, name, sha, rel)))
        elif host == 'raw':
            out.append(('raw', 'https://raw.githubusercontent.com/%s/%s/%s/%s' % (owner, name, sha, rel)))
    return out


def probe(url, expect_size, timeout=25):
    """Can anyone on the internet download exactly this file from this address?"""
    req = urllib.request.Request(url, headers={'Range': 'bytes=0-0', 'User-Agent': 'shufflebot/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, ctype = r.status, (r.headers.get('Content-Type') or '').split(';')[0]
            crange, clen = r.headers.get('Content-Range') or '', r.headers.get('Content-Length')
            r.read(1)
    except urllib.error.HTTPError as e:
        return False, 'HTTP %s' % e.code
    except Exception as e:
        return False, type(e).__name__
    total = None
    if status == 206 and '/' in crange and crange.rsplit('/', 1)[1].isdigit():
        total = int(crange.rsplit('/', 1)[1])
    elif status == 200 and clen and clen.isdigit():
        total = int(clen)
    if ctype == 'text/html':
        return False, 'dosya yerine web sayfası geldi'
    if total is not None and total != expect_size:
        return False, 'boyut tutmuyor (%s, beklenen %s)' % (total, expect_size)
    return True, ctype or 'tür belirtilmemiş'


def pick_host(ctx, post, tried, verbose=False):
    """First host that really serves the video (and the cover, when it can)."""
    video = util.path(post['video'])
    if not os.path.exists(video):
        return None, 'video dosyası depoda yok: ' + post['video']
    size = os.path.getsize(video)
    why = []
    for name, url in media_urls(ctx, post['video']):
        if name in tried:
            continue
        ok, note = probe(url, size)
        if verbose:
            util.log('   %-8s %s  (%s)' % (name, 'ulaşılıyor' if ok else 'ulaşılamıyor', note))
        if not ok:
            why.append('%s: %s' % (name, note))
            continue
        cover_url = None
        cover = post.get('cover')
        if cover and os.path.exists(util.path(cover)):
            curl = dict(media_urls(ctx, cover)).get(name)
            if curl and probe(curl, os.path.getsize(util.path(cover)))[0]:
                cover_url = curl
        return (name, url, cover_url), None
    return None, '; '.join(why) or 'denenecek adres kalmadı'


def adopt(ctx, media):
    """A queued video that already sits on the account (shared by hand, or by a run whose answer got lost) is recorded as posted."""
    state, now, off = ctx.state, util.now(), ctx.cfg['tz_offset_hours']
    pend = state.get('pending')
    for q in ctx.queue:
        pid = q['id']
        post = ctx.posts.get(pid) or {}
        needle = (post.get('match') or '').lower()
        if posted(state, pid) or not needle:
            continue
        for m in media:
            ts = util.parse_ts(m.get('timestamp')) or now
            if needle in (m.get('caption') or '').lower() and now - ts < 20 * 86400:
                ours = bool(pend and pend.get('pid') == pid)
                util.log('%s hesapta zaten var, kayda alındı%s' % (pid, '' if ours else ' (elle paylaşılmış)'))
                state['posts'][pid] = {'media_id': str(m.get('id')), 'posted_at': ts, 'permalink': m.get('permalink'),
                                       'comments': {}, 'adopted': not ours}
                state['days'].setdefault(util.day(ts, off), {})['posted'] = pid
                if ours:
                    state['pending'] = None
                break
    ctx.save()


def _poll(ctx, container_id, deadline):
    util.sleep(15)
    while True:
        info = ctx.client.container(container_id)
        code = str(info.get('status_code') or '')
        if code in FINAL:
            return code, str(info.get('status') or '')
        if util.now() >= deadline:
            return 'IN_PROGRESS', ''
        util.sleep(30)


def _give_up(ctx, pid, day, reason):
    d = ctx.state['days'].setdefault(day, {})
    d['attempts'] = d.get('attempts', 0) + 1
    ctx.state['pending'] = None
    ctx.save()
    title = (ctx.posts.get(pid) or {}).get('title') or pid
    alerts.raise_alert(ctx, 'post:' + pid, 'Video paylaşılamadı: %s (%s)' % (title, pid),
                       'Bot bugünkü videoyu Instagram\'a veremedi.\n\n**Sebep:** %s\n\nBot bir kez daha dener, olmazsa yarın aynı videoyla devam eder. '
                       'Videoyu elle paylaşırsan bot bunu fark eder ve sıradakine geçer.' % reason)


def _prepare(ctx, pid, post, day):
    """A container that is ready to publish ('PUBLISHED' if it turns out it already went out), or None."""
    state, client = ctx.state, ctx.client
    pend = state.get('pending')
    tried = list((pend or {}).get('tried') or [])
    deadline = util.now() + ctx.cfg['container_timeout_s']
    reason = ''
    while True:
        if not pend:
            host, why = pick_host(ctx, post, tried)
            if not host:
                _give_up(ctx, pid, day, reason or ('Video adresine ulaşılamadı (%s).' % why))
                return None
            name, video_url, cover_url = host
            try:
                cid = client.create_reel(video_url, post['caption'], cover_url)
            except ApiError as e:
                if e.auth:
                    raise
                util.log('Instagram videoyu kabul etmedi (%s):' % name, e)
                reason = 'Instagram videoyu kabul etmedi: %s' % e
                if e.rate or e.transient:
                    _give_up(ctx, pid, day, reason)
                    return None
                tried.append(name)
                continue
            pend = state['pending'] = {'pid': pid, 'container': cid, 'created': util.now(), 'day': day, 'host': name, 'tried': tried + [name]}
            ctx.save()
            util.log('video Instagram\'a verildi (%s), işlenmesi bekleniyor' % name)
        code, detail = _poll(ctx, pend['container'], deadline)
        if code in ('FINISHED', 'PUBLISHED'):
            return code if code == 'PUBLISHED' else pend['container']
        if code == 'IN_PROGRESS':
            util.log('video hâlâ işleniyor, sonraki çalışmada devam edilecek')
            return None
        util.log('Instagram videoyu işleyemedi (%s): %s %s' % (pend['host'], code, detail))
        reason = 'Instagram videoyu işleyemedi: %s %s' % (code, detail)
        tried = list(pend['tried'])
        state['pending'] = pend = None
        ctx.save()


def run(ctx, media):
    cfg, state, client = ctx.cfg, ctx.state, ctx.client
    now, off = util.now(), cfg['tz_offset_hours']
    today, post_ts, start, end = window(cfg, now)
    d = state['days'].setdefault(today, {})
    pend = state.get('pending')
    if pend and pend.get('day') != today:
        util.log('dünden kalan yükleme bırakıldı (%s)' % pend.get('pid'))
        state['pending'] = pend = None
    if d.get('posted') or d.get('skipped'):
        return
    if now < start:
        return
    if now > end and not pend:
        if not d.get('late'):
            d['late'] = True
            util.log('bugünün paylaşım saati geçti, video yarına kaldı')
        return
    if cfg.get('skip_if_posted_today') and not pend:
        ours = {str(p.get('media_id')) for p in state['posts'].values()}
        for m in media:
            if str(m.get('id')) not in ours and util.day(util.parse_ts(m.get('timestamp')), off) == today:
                d['skipped'] = 'hesapta bugün elle paylaşım var'
                util.log('hesapta bugün zaten bir paylaşım var, bot bugün paylaşmıyor')
                return
    item = {'id': pend['pid']} if pend else next_item(ctx, today)
    if not item:
        return
    pid = item['id']
    post = ctx.posts.get(pid)
    if not post:
        alerts.raise_alert(ctx, 'queue:' + pid, 'Kuyruktaki video tanımsız: ' + pid, '`queue.json` içindeki `%s` için `posts.json` içinde kayıt yok.' % pid)
        return
    if d.get('attempts', 0) >= 2 and not pend:
        return
    util.log('bugünün videosu: %s (%s)' % (post.get('title') or pid, pid))
    container = _prepare(ctx, pid, post, today)
    if container is None:
        return
    if container == 'PUBLISHED':            # an earlier run published it but never heard back
        adopt(ctx, client.recent_media(10))
        if not posted(state, pid):
            state['pending'] = None
        ctx.save()
    else:
        wait = post_ts - util.now()
        if wait > 0:
            util.log('paylaşım saati (%s) bekleniyor' % cfg['post_time'])
            util.sleep(wait)
        try:
            media_id = client.publish(container)
        except ApiError as e:
            if e.auth:
                raise
            pend = state['pending']
            pend['publish_tried'] = pend.get('publish_tried', 0) + 1
            ctx.save()
            util.log('yayınlama cevabı alınamadı, sonraki çalışmada kontrol edilecek:', e)
            if pend['publish_tried'] >= 3:
                _give_up(ctx, pid, today, 'Yayınlama adımı üç kez başarısız oldu: %s' % e)
            return
        state['posts'][pid] = {'media_id': media_id, 'posted_at': util.now(), 'comments': {}, 'host': (state.get('pending') or {}).get('host')}
        d['posted'] = pid
        state['pending'] = None
        ctx.save()
        util.log('PAYLAŞILDI: %s' % (post.get('title') or pid))
        try:
            state['posts'][pid]['permalink'] = client.media(media_id).get('permalink')
            ctx.save()
        except ApiError:
            pass
    if posted(state, pid):
        alerts.clear(ctx, 'post:' + pid, 'Video paylaşıldı.')
        engage.own_comments(ctx, pid)
