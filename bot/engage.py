"""Everything that happens under a post: our own first comments, the answer after 48 hours, replies to viewers."""
import os

from . import alerts, textgen, util
from .api import ApiError


def own_comments(ctx, pid):
    """The comments we add under a fresh post (the first is meant to be pinned by hand: the API cannot pin)."""
    cfg, state, client = ctx.cfg, ctx.state, ctx.client
    rec, post = state['posts'][pid], ctx.posts.get(pid) or {}
    if rec.get('adopted'):
        return
    done = rec.setdefault('comments', {})
    todo = [c for c in cfg['own_comments'] if c['key'] not in done and post.get(c['key'])]
    age = util.now() - rec['posted_at']
    if not todo or age > 6 * 3600:
        return
    if ctx.dry:
        util.log('(deneme) %s altına %d yorum yazılacaktı' % (pid, len(todo)))
        return
    if age > 120:                # an earlier run stopped half way: see what is already there
        try:
            for c in client.comments(rec['media_id'], max_pages=2):
                if client.mine(c):
                    for t in todo:
                        if (c.get('text') or '').strip() == post[t['key']].strip():
                            done[t['key']] = str(c.get('id'))
        except ApiError as e:
            if e.auth:
                raise
            util.log('yorumlar okunamadı:', e)
            return
        todo = [c for c in todo if c['key'] not in done]
    for c in todo:
        util.sleep(c.get('delay_s', 30))
        try:
            done[c['key']] = client.comment(rec['media_id'], post[c['key']])
        except ApiError as e:
            if e.auth:
                raise
            util.log('yorum yazılamadı (%s):' % c['key'], e)
            break
        ctx.save()
        util.log('yorum yazıldı: %s' % c['key'])


def finish_own_comments(ctx):
    for pid, rec in ctx.state['posts'].items():
        if rec.get('media_id') and not rec.get('adopted') and util.now() - rec['posted_at'] <= 6 * 3600:
            own_comments(ctx, pid)


def _is_reveal(text):
    t = (text or '').strip()
    return t.startswith('✅') or 'ANSWER:' in t.upper()


def reveals(ctx):
    """48 hours after a post, the answer goes into the comments (unless it is already there)."""
    cfg, state, client = ctx.cfg, ctx.state, ctx.client
    now = util.now()
    due = sorted(((rec['posted_at'], pid) for pid, rec in state['posts'].items()
                  if rec.get('media_id') and not rec.get('reveal')
                  and cfg['reveal_after_hours'] * 3600 <= now - rec['posted_at'] <= cfg['reveal_max_age_days'] * 86400))
    if not due:
        return
    answers = ctx.answers()
    if answers is None:
        return
    for _, pid in due:
        rec = state['posts'][pid]
        ans = answers.get(pid)
        if not ans or not ans.get('reveal'):
            alerts.raise_alert(ctx, 'answer:' + pid, 'Cevabı bilinmeyen video: ' + pid,
                               '`%s` paylaşılalı 48 saat oldu ama `secrets.enc` içinde cevabı yok. Cevap yorumunu elle atman gerekiyor.' % pid)
            continue
        try:
            found = next((c for c in client.comments(rec['media_id'], max_pages=cfg['reveal_scan_pages'])
                          if client.mine(c) and _is_reveal(c.get('text'))), None)
            if found:
                rec['reveal'] = {'id': str(found.get('id')), 'at': util.now(), 'by': 'el'}
                util.log('%s: cevap yorumu zaten atılmış' % pid)
            elif ctx.dry:
                util.log('(deneme) %s için cevap yorumu yazılacaktı' % pid)
                continue
            else:
                rec['reveal'] = {'id': client.comment(rec['media_id'], ans['reveal']), 'at': util.now()}
                util.log('%s: cevap yorumu yazıldı' % pid)
            ctx.save()
        except ApiError as e:
            if e.auth:
                raise
            util.log('%s: cevap yorumu yazılamadı:' % pid, e)


def _blocked(e):
    """Instagram saying "you are doing this too much" (as opposed to one comment that cannot be answered)."""
    text = (e.message or '').lower()
    return e.code == 368 or any(w in text for w in ('abusive', 'spam', 'blocked', 'restricted', 'too many', 'try again later'))


def replies(ctx):
    """Answer new comments, newest first, never the same sentence twice in a row."""
    cfg, state, client = ctx.cfg['replies'], ctx.state, ctx.client
    ctx.reply_round = {'sent': 0, 'left': 0, 'open': False}      # read by main.another_round()
    if not cfg.get('enabled'):
        return
    now = util.now()
    if state.get('reply_pause_until', 0) > now:
        util.log('yanıtlar %s\'e kadar bekletiliyor (Instagram sınır koydu)' % util.stamp(state['reply_pause_until'], ctx.cfg['tz_offset_hours']))
        return
    used = len([t for t in state['reply_times'] if now - t < 86400])
    room = cfg['daily_cap'] - used
    # part of the day's allowance is kept for comments under a video in its first hours, when replies matter most
    room_old = room - cfg.get('fresh_reserve', 0)
    budget = min(cfg['per_run'], room)
    if budget <= 0:
        util.log('bugünkü yanıt sınırı doldu')
        return

    def fresh(pid):
        return now - state['posts'][pid]['posted_at'] <= cfg.get('fresh_hours', 3) * 3600
    recent = sorted(((rec['posted_at'], pid) for pid, rec in state['posts'].items()
                     if rec.get('media_id') and now - rec['posted_at'] <= cfg['media_lookback_days'] * 86400), reverse=True)[:cfg['max_media']]
    # Normally a round reads only as far as it needs to stay busy. Once per run (its first round) and in a trial run
    # everything is counted instead, so the log shows how many comments are really waiting and how many were missed.
    survey = ctx.dry or os.environ.get('BOT_ROUND') == '1'
    pages = max(cfg.get('scan_pages', 6), cfg.get('survey_pages', 40)) if survey else cfg.get('scan_pages', 6)
    found, tally, met = [], {}, set()
    for _, pid in recent:
        rec = state['posts'][pid]
        closed = room_old <= 0 and not fresh(pid)         # nothing may be written there today...
        if closed and not survey:
            continue                                      # ...so there is no need to read it
        count = tally[pid] = {'all': 0, 'waiting': 0, 'missed': 0}
        if survey:
            try:
                total = client.media_counts(rec['media_id']).get('comments')
                if isinstance(total, int):
                    count['total'] = total                # Instagram's own figure, replies included
            except ApiError as e:
                if e.auth:
                    raise                                 # anything else: the count simply goes without this figure
        try:
            for c in client.comments(rec['media_id'], max_pages=pages):
                if len(found) >= budget * 3 and not survey:
                    break                                 # plenty for this run; the rest waits for the next one
                cid = str(c.get('id') or '')
                if not cid or cid in met or c.get('parent_id') or c.get('hidden') or client.mine(c):
                    continue
                met.add(cid)                              # a list that grows while it is read can show a comment twice
                count['all'] += 1
                if cid in state['replied']:
                    continue
                ts = util.parse_ts(c.get('timestamp'))
                old = bool(ts) and now - ts > cfg['comment_max_age_hours'] * 3600
                if old and not survey:
                    continue
                if any(client.mine(r) for r in ((c.get('replies') or {}).get('data') or [])):
                    if not old:
                        state['replied'][cid] = now      # already answered, by hand or by an earlier run
                    continue
                kind = textgen.classify(c.get('text') or '', int((ctx.posts.get(pid) or {}).get('top') or 12))
                if not kind:
                    if not old:
                        state['replied'][cid] = now      # spam, insults, things we do not understand: left alone
                    continue
                if old:
                    count['missed'] += 1                  # deserved a reply and never got one: too late now
                    continue
                count['waiting'] += 1
                if not closed:
                    found.append((ts or now, cid, pid, kind))
        except ApiError as e:
            if e.auth:
                raise
            util.log('%s: yorumlar okunamadı:' % pid, e)
            if e.rate:
                break
    # the new video's commenters first (they are still around), then whoever wrote most recently
    found.sort(key=lambda item: (fresh(item[2]), item[0], item[1]), reverse=True)
    waiting = sum(n['waiting'] for n in tally.values())
    if survey:
        for _, pid in recent:
            n = tally.get(pid)
            if n and (n['all'] or n.get('total')):
                util.log('sayım %s (%s): %d yorum%s, %d yanıt bekliyor, %d süresi geçtiği için yanıtsız'
                         % (pid, (ctx.posts.get(pid) or {}).get('title') or '?', n['all'],
                            ' okundu (Instagram toplamı %d, yanıtlar dahil)' % n['total'] if 'total' in n else '', n['waiting'], n['missed']))
        state['survey'] = {'at': now, 'counts': tally}
    if found and ctx.dry:
        kinds = {}
        for item in found:
            kinds[item[3][0]] = kinds.get(item[3][0], 0) + 1
        util.log('yanıt bekleyen yorum: %d (%s); bir çalışmada en çok %d tanesi yanıtlanır' % (len(found), ', '.join('%s %d' % kv for kv in sorted(kinds.items())), budget))
        budget = min(budget, 5)                            # a few examples are enough in the log
    elif survey and waiting and not ctx.dry:
        util.log('yanıt bekleyen yorum: %d' % waiting)
    elif found:
        util.log('yanıt bekleyen yorum: %s%d' % ('en az ' if len(found) >= budget * 3 else '', len(found)))
    if survey and waiting > len(found):
        util.log('bunların %d tanesi eski videoların bugünkü yanıt payı dolduğu için bekliyor' % (waiting - len(found)))
    answers = None
    sent = seen = kept_back = 0
    halted = False
    for _, cid, pid, kind in found:
        if sent >= budget:
            break
        seen += 1
        if cid in state['replied']:
            continue                                      # never two replies to one comment, whatever the list said
        if sent >= room_old and not fresh(pid):
            kept_back += 1                                # stays waiting: tomorrow, or when today's older replies age out
            continue
        rec = state['posts'][pid]
        revealed = bool(rec.get('reveal'))
        number = None
        if revealed and kind[0] in ('guess', 'ask'):      # the answer is only ever looked at once it is public
            if answers is None:
                answers = ctx.answers() or {}
            number = (answers.get(pid) or {}).get('n')
        hours_left = (rec['posted_at'] + ctx.cfg['reveal_after_hours'] * 3600 - util.now()) / 3600
        text = textgen.reply(kind, revealed, number, hours_left, ctx.rng, state['recent_replies'], cfg['follow_cta_ratio'])
        if not text:
            state['replied'][cid] = util.now()
            continue
        if ctx.dry:
            util.log('(deneme) yanıt [%s]: %s' % (kind[0], text))
            state['recent_replies'].append(text)
            sent += 1
            continue
        if sent:
            util.sleep(ctx.rng.uniform(*cfg['gap_s']))
        try:
            client.reply(cid, text)
        except ApiError as e:
            if e.auth:
                raise
            util.log('yanıt yazılamadı:', e)
            halted = e.rate or e.transient or _blocked(e)
            if _blocked(e):
                state['reply_pause_until'] = util.now() + cfg.get('pause_hours_on_block', 12) * 3600
                ctx.save()
                alerts.raise_alert(ctx, 'reply_block', 'Instagram yorum yanıtlarını sınırladı',
                                   'Instagram bir yanıtı reddetti (%s). Bot yanıt yazmayı %d saat durdurdu, paylaşımlar etkilenmez. '
                                   'Sık tekrarlanırsa `config.json` → `replies` içindeki `per_run` ve `daily_cap` değerlerini düşürmek gerekir.'
                                   % (e.message, cfg.get('pause_hours_on_block', 12)))
                break
            if e.rate:
                state['reply_pause_until'] = util.now() + 3600
                break
            if e.transient:
                break
            state['replied'][cid] = util.now()            # e.g. the comment was deleted meanwhile: do not try again
            continue
        t = util.now()
        state['replied'][cid] = t
        state['reply_times'].append(t)
        state['recent_replies'].append(text)
        sent += 1
        ctx.save()
    left = len([1 for _, _, pid, _ in found[seen:] if sent < room_old or fresh(pid)])
    ctx.reply_round = {'sent': sent, 'left': left, 'open': not halted}
    if sent and not ctx.dry:
        util.log('%d yoruma yanıt verildi' % sent)
    elif not found and room_old > 0:
        util.log('yanıt bekleyen yeni yorum yok')
    if cfg.get('fresh_reserve', 0) and (kept_back or room_old - sent <= 0):   # say why the run stops here
        util.log('eski videoların bugünkü yanıt payı doldu; kalan %d yanıt yeni videonun ilk saatlerine ayrılı' % (room - sent))
    elif room - sent <= 0:
        util.log('bugünkü yanıt sınırı doldu')
