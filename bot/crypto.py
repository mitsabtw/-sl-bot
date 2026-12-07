"""Sealing small secrets with BOT_KEY, standard library only.

Stream cipher: HMAC-SHA256(enc_key, nonce || counter) in counter mode, then an HMAC-SHA256 tag over the
nonce and ciphertext with a separate key (encrypt-then-MAC). Output: "v1." + base64url(nonce | ciphertext | tag).
"""
import base64
import hashlib
import hmac
import os

PREFIX = 'v1.'


class BadKey(Exception):
    pass


def _master(key):
    key = (key or '').strip()
    try:
        raw = bytes.fromhex(key)
    except ValueError:
        raw = b''
    if len(raw) < 16:
        raise BadKey('BOT_KEY is missing or is not the hex key that was given at setup')
    return raw


def _keys(key):
    master = _master(key)
    return (hmac.new(master, b'shufflebot enc v1', hashlib.sha256).digest(),
            hmac.new(master, b'shufflebot mac v1', hashlib.sha256).digest())


def _stream(enc_key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(enc_key, nonce + counter.to_bytes(8, 'big'), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def seal(key, plaintext):
    if isinstance(plaintext, str):
        plaintext = plaintext.encode('utf-8')
    enc_key, mac_key = _keys(key)
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(plaintext, _stream(enc_key, nonce, len(plaintext))))
    tag = hmac.new(mac_key, b'v1' + nonce + ct, hashlib.sha256).digest()
    return PREFIX + base64.urlsafe_b64encode(nonce + ct + tag).decode('ascii')


def unseal(key, token):
    enc_key, mac_key = _keys(key)
    token = (token or '').strip()
    if not token.startswith(PREFIX):
        raise BadKey('not a sealed value')
    try:
        raw = base64.urlsafe_b64decode(token[len(PREFIX):].encode('ascii'))
    except Exception:
        raise BadKey('sealed value is damaged')
    if len(raw) < 48:
        raise BadKey('sealed value is damaged')
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, hmac.new(mac_key, b'v1' + nonce + ct, hashlib.sha256).digest()):
        raise BadKey('BOT_KEY does not match this sealed value')
    return bytes(a ^ b for a, b in zip(ct, _stream(enc_key, nonce, len(ct))))


def fingerprint(key, value):
    """Short keyed fingerprint, safe to keep in the public state file."""
    return hmac.new(_master(key), b'fp:' + value.encode('utf-8'), hashlib.sha256).hexdigest()[:16]
