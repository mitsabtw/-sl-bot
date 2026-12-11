"""The Instagram API, in either of Meta's two set-ups. Nothing in here prints or stores the token.

  ig: "Instagram Login"  - token starts with IG,  host graph.instagram.com, the account is /me
  fb: "Unified Login" (new apps) or Facebook Login - token starts with EAA, host graph.facebook.com,
      the account id comes from /me/assigned_instagram_accounts
"""
import json
import urllib.error
import urllib.parse
import urllib.request

from . import util

# asked for in this order: if the API refuses a field we fall back to a smaller set
COMMENT_FIELDS = [
    'id,text,timestamp,username,hidden,like_count,from,parent_id,replies{id,username,timestamp,from}',
    'id,text,timestamp,username,replies{id,username}',
    'id,text,timestamp,username',
]
RATE_CODES = (4, 17, 32, 613)


class ApiError(Exception):
    def __init__(self, status=0, code=0, subcode=0, message='', transient=False):
        self.status, self.code, self.subcode, self.message, self.transient = status, code, subcode, message, transient
        super().__init__('HTTP %s, kod %s/%s: %s' % (status, code, subcode, message))

    @property
    def auth(self):
        return self.code == 190 or self.status == 401

    @property
    def rate(self):
        return self.code in RATE_CODES or self.status == 429


HOSTS = {'ig': 'https://graph.instagram.com', 'fb': 'https://graph.facebook.com'}


def flavor_of(token):
    return 'ig' if token.startswith('IG') else 'fb'


class Client:
    def __init__(self, cfg, token, timeout=45):
        import os
        self.flavor = cfg.get('api') if cfg.get('api') in HOSTS else flavor_of(token)
        self.base = (os.environ.get('BOT_API_BASE') or HOSTS[self.flavor]).rstrip('/')
        version = cfg.get('api_version') or {}
        self.version = version.get(self.flavor, 'v26.0') if isinstance(version, dict) else str(version)
        self.want_username = str(cfg.get('ig_username') or '').lstrip('@').lower()
        self.token = token
        self.timeout = timeout
        self.ig_id = ''
        self.ids = set()
        self.username = ''
        self.use_me = False
        self._cf = 0
        self.calls = 0
        self.usage = 0          # highest "percent of the allowance used" Meta has reported during this run

    # ---- transport ----
    def _request(self, method, url, body):
        req = urllib.request.Request(url, data=body, method=method, headers={'User-Agent': 'shufflebot/1.0', 'Accept': 'application/json'})
        if body is not None:
            req.add_header('Content-Type', 'application/x-www-form-urlencoded')
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                self._note_usage(r.headers)
        except urllib.error.HTTPError as e:
            raw = e.read() or b''
            self._note_usage(e.headers)
            try:
                err = (json.loads(raw.decode('utf-8', 'replace')) or {}).get('error') or {}
            except ValueError:
                err = {}
            code = int(err.get('code') or 0)
            raise ApiError(e.code, code, int(err.get('error_subcode') or 0), str(err.get('message') or raw[:200].decode('utf-8', 'replace')),
                           transient=bool(err.get('is_transient')) or e.code >= 500 or code in (1, 2)) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:     # never keep the url: it carries the token
            raise ApiError(0, 0, 0, 'ağ hatası (%s)' % (getattr(e, 'reason', None) or type(e).__name__), transient=True) from None
        try:
            return json.loads(raw.decode('utf-8'))
        except ValueError:
            raise ApiError(200, 0, 0, 'okunamayan cevap', transient=True) from None

    def _note_usage(self, headers):
        """Meta reports, with every answer, how much of the call allowance is used up (in percent)."""
        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ('call_count', 'total_time', 'total_cputime') and isinstance(v, (int, float)):
                        yield v
                    else:
                        yield from walk(v)
            elif isinstance(node, list):
                for v in node:
                    yield from walk(v)
        for name in ('X-App-Usage', 'X-Business-Use-Case-Usage'):
            try:
                value = headers.get(name) if headers is not None else None
                if value:
                    self.usage = max([self.usage] + [int(v) for v in walk(json.loads(value))])
            except (ValueError, TypeError, AttributeError):
                pass

    def call(self, method, path, params=None, versioned=True, tries=None):
        p = {k: v for k, v in (params or {}).items() if v is not None}
        p['access_token'] = self.token
        url = self.base + ('/' + self.version if versioned else '') + path
        query = urllib.parse.urlencode(p)
        body = None
        if method == 'GET':
            url += '?' + query
        else:
            body = query.encode('utf-8')
        tries = tries or (3 if method == 'GET' else 1)      # writes are never repeated blindly
        for i in range(tries):
            self.calls += 1
            try:
                return self._request(method, url, body)
            except ApiError as e:
                if e.transient and i + 1 < tries:
                    util.sleep(3 * (i + 1))
                    continue
                raise

    def _user(self, method, edge, params=None):
        """An edge of our own account: by id, or through /me if the id form is refused."""
        if self.flavor == 'fb':
            return self.call(method, '/%s/%s' % (self.ig_id, edge), params)
        if self.ig_id and not self.use_me:
            try:
                return self.call(method, '/%s/%s' % (self.ig_id, edge), params)
            except ApiError as e:
                if not (e.code == 100 and e.status == 400):
                    raise
            out = self.call(method, '/me/' + edge, params)
            self.use_me = True
            return out
        return self.call(method, '/me/' + edge, params)

    # ---- account ----
    def whoami(self):
        if self.flavor == 'fb':
            return self._whoami_fb()
        try:
            me = self.call('GET', '/me', {'fields': 'user_id,username,media_count'})
        except ApiError as e:
            if e.code != 100:
                raise
            me = self.call('GET', '/me', {'fields': 'id,username,media_count'})
        self.ids = {str(v) for v in (me.get('user_id'), me.get('id')) if v}
        self.ig_id = str(me.get('user_id') or me.get('id') or '')
        self.username = str(me.get('username') or '')
        return me

    def _whoami_fb(self):
        accounts = []
        try:
            accounts = self.call('GET', '/me/assigned_instagram_accounts', {'fields': 'id,username'}).get('data') or []
        except ApiError as e:
            if e.auth or e.code != 100:
                raise
        if not accounts:        # a classic Facebook Login token reaches the account through its Page
            try:
                pages = self.call('GET', '/me/accounts', {'fields': 'instagram_business_account{id,username}'}).get('data') or []
            except ApiError as e:
                if e.auth or e.code != 100:
                    raise
                pages = []
            accounts = [p['instagram_business_account'] for p in pages if p.get('instagram_business_account')]
        if not accounts:
            raise ApiError(200, 0, 0, 'bu anahtarla paylaşılmış bir Instagram hesabı yok')
        names = [str(a.get('username') or '') for a in accounts]
        pick = next((a for a in accounts if str(a.get('username') or '').lower() == self.want_username), None)
        if pick is None:
            if self.want_username and len(accounts) > 1:
                raise ApiError(200, 0, 0, 'anahtar şu hesapları görüyor: %s; config.json içindeki ig_username bunlardan biri değil' % ', '.join(names))
            pick = accounts[0]
        self.ig_id = str(pick.get('id') or '')
        self.ids = {self.ig_id}
        self.username = str(pick.get('username') or '')
        return {'user_id': self.ig_id, 'username': self.username, 'accounts': names}

    def token_info(self):
        """Expiry and permissions of a Facebook-side token, when Meta is willing to tell (best effort)."""
        if self.flavor != 'fb':
            return None
        try:
            return self.call('GET', '/debug_token', {'input_token': self.token}).get('data') or None
        except ApiError:
            return None

    def refresh(self):
        return self.call('GET', '/refresh_access_token', {'grant_type': 'ig_refresh_token'}, versioned=False, tries=2)

    # ---- publishing ----
    def create_reel(self, video_url, caption, cover_url=None):
        return str(self._user('POST', 'media', {'media_type': 'REELS', 'video_url': video_url, 'caption': caption,
                                                'cover_url': cover_url, 'share_to_feed': 'true'})['id'])

    def container(self, container_id):
        return self.call('GET', '/' + container_id, {'fields': 'status_code,status'})

    def publish(self, container_id):
        return str(self._user('POST', 'media_publish', {'creation_id': container_id})['id'])

    def media(self, media_id):
        return self.call('GET', '/' + media_id, {'fields': 'id,permalink,timestamp'})

    def media_counts(self, media_id):
        """Instagram's own totals for a post. Its comment total includes the replies, ours too."""
        d = self.call('GET', '/' + media_id, {'fields': 'comments_count,like_count'})
        return {'comments': d.get('comments_count'), 'likes': d.get('like_count')}

    def recent_media(self, limit=25):
        return self._user('GET', 'media', {'fields': 'id,caption,timestamp,permalink', 'limit': limit}).get('data') or []

    # ---- comments ----
    def comments(self, media_id, max_pages=1, limit=50):
        after = None
        for _ in range(max_pages):
            while True:
                try:
                    page = self.call('GET', '/%s/comments' % media_id, {'fields': COMMENT_FIELDS[self._cf], 'limit': limit, 'after': after})
                    break
                except ApiError as e:
                    if e.code == 100 and self._cf + 1 < len(COMMENT_FIELDS):
                        self._cf += 1
                        continue
                    raise
            data = page.get('data') or []
            for c in data:
                yield c
            paging = page.get('paging') or {}
            after = (paging.get('cursors') or {}).get('after')
            if not data or not after or not paging.get('next'):
                break

    def comment(self, media_id, text):
        return str(self.call('POST', '/%s/comments' % media_id, {'message': text})['id'])

    def reply(self, comment_id, text):
        return str(self.call('POST', '/%s/replies' % comment_id, {'message': text})['id'])

    def mine(self, c):
        """Was this comment written by our own account?"""
        f = c.get('from') or {}
        name = str(c.get('username') or f.get('username') or '').lower()
        if name and name == self.username.lower():
            return True
        u = c.get('user')
        uid = str(u.get('id') if isinstance(u, dict) else (u or ''))
        return bool(self.ids) and (str(f.get('id') or '') in self.ids or uid in self.ids)
