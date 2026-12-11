"""A small stand-in for Instagram's API, a file host and GitHub's issue API, for testing the bot offline."""
import json
import os
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def iso(ts):
    return time.strftime('%Y-%m-%dT%H:%M:%S+0000', time.gmtime(ts))


class Fake:
    def __init__(self, clock, files_root):
        self.clock, self.files_root = clock, files_root
        self.tokens = {}                    # valid token -> 'ig' | 'fb'
        self.account = {'user_id': '17841400000000001', 'id': '24680', 'username': 'shufflelab.games'}
        self.media, self.containers, self.calls, self.issues = [], {}, [], []
        self.seq = 5000
        self.ready_after = 2                # status polls until a container is FINISHED
        self.fail_marker = set()            # a video url containing one of these cannot be processed
        self.down = set()                   # file-host labels that answer 404
        self.publish_lost = False           # publish works but the answer never arrives
        self.refresh_to = None              # token handed out by refresh_access_token
        self.fb_expires_at = 0
        self.scopes = ['instagram_basic', 'instagram_content_publish', 'instagram_manage_comments', 'instagram_manage_messages']
        self.reply_fail = None              # (http status, code) for POST replies
        self.usage = None                   # percent of the call allowance reported in the answer headers
        self.no_counts = False              # asking a post for its totals is refused
        self.page_overlap = 0               # each page of comments repeats this many from the page before
        self.broken = False                 # every API call answers "temporarily unavailable"
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, obj, headers=None, raw=None):
                body = raw if raw is not None else json.dumps(obj).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', (headers or {}).pop('Content-Type', 'application/json'))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method):
                u = urllib.parse.urlsplit(self.path)
                params = dict(urllib.parse.parse_qsl(u.query))
                n = int(self.headers.get('Content-Length') or 0)
                raw = self.rfile.read(n) if n else b''
                if raw:
                    if 'json' in (self.headers.get('Content-Type') or ''):
                        params.update(json.loads(raw.decode('utf-8')))
                    else:
                        params.update(dict(urllib.parse.parse_qsl(raw.decode('utf-8'))))
                status, obj, extra = fake.route(method, u.path, params, self.headers)
                if fake.usage is not None and not u.path.startswith(('/files/', '/gh/')):
                    extra = dict(extra or {})
                    extra['X-Business-Use-Case-Usage'] = json.dumps({'17841400000000001': [
                        {'type': 'instagram', 'call_count': fake.usage, 'total_cputime': 3, 'total_time': 4, 'estimated_time_to_regain_access': 0}]})
                if isinstance(obj, bytes):
                    self._send(status, None, extra, raw=obj)
                else:
                    self._send(status, obj, extra)

            def do_GET(self):
                self._handle('GET')

            def do_POST(self):
                self._handle('POST')

            def do_PATCH(self):
                self._handle('PATCH')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()

    # ---- helpers for tests ----
    def new_id(self):
        self.seq += 1
        return str(17900000000000000 + self.seq)

    def add_media(self, caption, ts=None):
        m = {'id': self.new_id(), 'caption': caption, 'timestamp': self.clock() if ts is None else ts, 'comments': []}
        m['permalink'] = 'https://www.instagram.com/reel/%s/' % m['id'][-6:]
        self.media.insert(0, m)
        return m

    def add_comment(self, media, text, username='viewer', ts=None, hidden=False, replies=()):
        c = {'id': self.new_id(), 'text': text, 'username': username, 'timestamp': self.clock() if ts is None else ts, 'hidden': hidden,
             'replies': [{'id': self.new_id(), 'text': t, 'username': u, 'timestamp': self.clock()} for u, t in replies]}
        media['comments'].insert(0, c)
        return c

    def writes(self):
        return [c for c in self.calls if c[0] != 'GET' and not c[1].startswith('/gh/')]

    def find_media(self, mid):
        return next((m for m in self.media if m['id'] == mid), None)

    def find_comment(self, cid):
        for m in self.media:
            for c in m['comments']:
                if c['id'] == cid:
                    return m, c
        return None, None

    # ---- the API ----
    def err(self, status, code, message, subcode=0):
        return status, {'error': {'message': message, 'type': 'OAuthException', 'code': code, 'error_subcode': subcode}}, None

    def comment_json(self, c):
        own = c['username'] == self.account['username']
        out = {'id': c['id'], 'text': c['text'], 'timestamp': iso(c['timestamp']), 'username': c['username'], 'hidden': c['hidden'], 'like_count': 0,
               'from': {'id': self.account['user_id'] if own else 'u' + c['username'], 'username': c['username']}}
        if c['replies']:
            out['replies'] = {'data': [{'id': r['id'], 'username': r['username'], 'timestamp': iso(r['timestamp']),
                                        'from': {'id': 'x', 'username': r['username']}} for r in c['replies']]}
        return out

    def route(self, method, path, p, headers):
        if path.startswith('/files/'):
            return self.files(path, headers)
        if path.startswith('/gh/'):
            return self.github(method, path, p)
        path = re.sub(r'^/v\d+\.\d+', '', path)
        self.calls.append((method, path, {k: v for k, v in p.items() if k != 'access_token'}, p.get('access_token')))
        if self.broken:
            return self.err(500, 2, 'An unexpected error has occurred. Please retry your request later.')
        kind = self.tokens.get(p.get('access_token'))
        if not kind:
            return self.err(400, 190, 'Error validating access token: Session has expired')
        acc = self.account
        seg = [s for s in path.split('/') if s]
        user = {acc['user_id'], acc['id']} | ({'me'} if kind == 'ig' else set())
        if seg == ['me']:
            if kind == 'ig':
                return 200, {'user_id': acc['user_id'], 'id': acc['id'], 'username': acc['username'], 'media_count': len(self.media)}, None
            return 200, {'id': '999', 'client_business_id': '1'}, None
        if seg == ['me', 'assigned_instagram_accounts']:
            if kind != 'fb':
                return self.err(400, 100, 'Tried accessing nonexisting field (assigned_instagram_accounts)')
            return 200, {'data': [{'id': acc['user_id'], 'username': acc['username']}]}, None
        if seg == ['me', 'accounts']:
            return 200, {'data': []}, None
        if seg == ['debug_token']:
            return 200, {'data': {'is_valid': True, 'expires_at': self.fb_expires_at, 'scopes': self.scopes}}, None
        if seg == ['refresh_access_token']:
            if kind != 'ig' or not self.refresh_to or p.get('grant_type') != 'ig_refresh_token':
                return self.err(400, 100, 'cannot refresh')
            self.tokens[self.refresh_to] = 'ig'
            return 200, {'access_token': self.refresh_to, 'token_type': 'bearer', 'expires_in': 5184000}, None
        if len(seg) == 2 and seg[0] in user and seg[1] == 'media':
            if method == 'POST':
                if p.get('media_type') != 'REELS' or not p.get('video_url'):
                    return self.err(400, 100, 'Invalid parameter')
                cid = self.new_id()
                self.containers[cid] = dict(p, polls=0, published=None, created=self.clock())
                return 200, {'id': cid}, None
            return 200, {'data': [{'id': m['id'], 'caption': m['caption'], 'timestamp': iso(m['timestamp']), 'permalink': m['permalink']}
                                  for m in self.media[:int(p.get('limit') or 25)]]}, None
        if len(seg) == 2 and seg[0] in user and seg[1] == 'media_publish' and method == 'POST':
            c = self.containers.get(p.get('creation_id'))
            if not c or c['polls'] < self.ready_after or any(x in c['video_url'] for x in self.fail_marker):
                return self.err(400, 9007, 'The media is not ready for publishing', 2207027)
            if not c['published']:
                c['published'] = self.add_media(c.get('caption') or '')['id']
            if self.publish_lost:
                self.publish_lost = False
                return 500, {'error': {'message': 'An unknown error occurred', 'code': 1, 'is_transient': True}}, None
            return 200, {'id': c['published']}, None
        if len(seg) == 1 and seg[0] in self.containers:
            c = self.containers[seg[0]]
            c['polls'] += 1
            if c['published']:
                return 200, {'status_code': 'PUBLISHED', 'id': seg[0]}, None
            if any(x in c['video_url'] for x in self.fail_marker):
                return 200, {'status_code': 'ERROR', 'status': 'Error: Media download has failed (2207052)', 'id': seg[0]}, None
            return 200, {'status_code': 'FINISHED' if c['polls'] >= self.ready_after else 'IN_PROGRESS', 'id': seg[0]}, None
        if len(seg) == 1 and self.find_media(seg[0]):
            m = self.find_media(seg[0])
            if 'comments_count' in (p.get('fields') or ''):
                if self.no_counts:
                    return self.err(400, 100, 'Tried accessing nonexisting field (comments_count)')
                return 200, {'id': m['id'], 'comments_count': len(m['comments']) + sum(len(c['replies']) for c in m['comments']), 'like_count': 7}, None
            return 200, {'id': m['id'], 'permalink': m['permalink'], 'timestamp': iso(m['timestamp'])}, None
        if len(seg) == 2 and seg[1] == 'comments' and self.find_media(seg[0]):
            m = self.find_media(seg[0])
            if method == 'POST':
                if not p.get('message'):
                    return self.err(400, 100, 'message required')
                c = self.add_comment(m, p['message'], username=acc['username'])
                return 200, {'id': c['id']}, None
            limit, start = int(p.get('limit') or 50), int(p.get('after') or 0)
            page = m['comments'][start:start + limit]
            out = {'data': [self.comment_json(c) for c in page]}
            if page:
                out['paging'] = {'cursors': {'before': str(start), 'after': str(start + limit - (self.page_overlap if len(page) == limit else 0))}}
                if start + limit < len(m['comments']):
                    out['paging']['next'] = 'https://example.invalid/next'
            return 200, out, None
        if len(seg) == 2 and seg[1] == 'replies' and method == 'POST':
            m, c = self.find_comment(seg[0])
            if not c:
                return self.err(400, 100, 'Unsupported post request. Object does not exist', 33)
            if self.reply_fail:
                return self.err(self.reply_fail[0], self.reply_fail[1], 'reply refused')
            if c['hidden']:
                return self.err(400, 100, 'cannot reply to a hidden comment')
            r = {'id': self.new_id(), 'text': p.get('message') or '', 'username': acc['username'], 'timestamp': self.clock()}
            c['replies'].append(r)
            return 200, {'id': r['id']}, None
        return self.err(400, 100, 'Unsupported request: %s %s' % (method, path))

    def files(self, path, headers):
        _, _, label, rel = path.split('/', 3)
        full = os.path.join(self.files_root, rel)
        if label in self.down or not os.path.isfile(full):
            return 404, b'not found', {'Content-Type': 'text/plain'}
        data = open(full, 'rb').read()
        ctype = 'video/mp4' if rel.endswith('.mp4') else 'image/jpeg'
        rng = headers.get('Range')
        if rng and rng.startswith('bytes='):
            a, _, b = rng[6:].partition('-')
            a = int(a or 0)
            b = min(int(b) if b else len(data) - 1, len(data) - 1)
            return 206, data[a:b + 1], {'Content-Type': ctype, 'Content-Range': 'bytes %d-%d/%d' % (a, b, len(data))}
        return 200, data, {'Content-Type': ctype}

    def github(self, method, path, p):
        m = re.match(r'^/gh/repos/[^/]+/[^/]+/issues(?:/(\d+))?(/comments)?$', path)
        if not m:
            return 404, {'message': 'Not Found'}, None
        if m.group(1) is None and method == 'POST':
            self.issues.append({'number': len(self.issues) + 1, 'title': p.get('title'), 'body': p.get('body'), 'state': 'open', 'comments': []})
            return 201, {'number': len(self.issues)}, None
        issue = self.issues[int(m.group(1)) - 1]
        if m.group(2):
            issue['comments'].append(p.get('body'))
            return 201, {'id': 1}, None
        issue['state'] = p.get('state') or issue['state']
        return 200, {'number': issue['number'], 'state': issue['state']}, None
