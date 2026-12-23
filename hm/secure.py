"""Encryption for linked machines: this machine's certificate, the runner's TLS socket, a client that
checks who answers before it sends anything, and the pairing code that carries what it checks.

No authority signs the certificate. The pairing code holds its SHA-256 fingerprint instead, so the
other machine knows exactly which certificate to expect (docs/adr/0001-links.md).
"""
import base64
import hashlib
import hmac
import http.client
import os
import secrets
import shutil
import socket
import ssl
import sys
import tempfile
from http.server import ThreadingHTTPServer

from .util import run

CODE_PREFIX = "BR1-"
FINGERPRINT_BYTES, ID_BYTES, KEY_BYTES = 32, 4, 24
HANDSHAKE_TIMEOUT = 10
IDLE_TIMEOUT = 30  # a linked machine that stops reading or writing can't hold a thread longer than this


class WrongMachine(RuntimeError):
    """Something else answered at that address. Raised before any request is sent."""


class NotEncrypted(RuntimeError):
    """Something answered, but it doesn't speak TLS."""


# ---------------------------------------------------------------- this machine's certificate

def identity(path):
    """Make the certificate and its private key once, in one file that only this user can read.
    The caller holds the lock that keeps a second process from doing the same."""
    if os.path.exists(path):
        return path
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=folder, prefix="identity.")  # mode 700, and on the same disk for os.replace
    try:
        conf, key, cert, both = (os.path.join(tmp, n) for n in ("conf", "key", "cert", "both"))
        with open(conf, "w") as f:
            f.write("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nCN = brumesse\n")
        for cmd in (["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", key],
                    ["openssl", "req", "-x509", "-new", "-sha256", "-key", key, "-days", "7300",
                     "-config", conf, "-out", cert]):
            code, out = run(cmd, timeout=20)
            if code != 0:
                raise RuntimeError("can't make the certificate for linked machines: %s" % (out or "openssl failed"))
        with os.fdopen(os.open(both, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            for part in (key, cert):
                with open(part) as src:
                    f.write(src.read())
        server_context(both)  # never keep a file that can't be used
        os.replace(both, path)
    except (OSError, ValueError) as e:
        raise RuntimeError("can't make the certificate for linked machines: %s" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return path


def fingerprint(path):
    with open(path) as f:
        text = f.read()
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(text[text.index(ssl.PEM_HEADER):].strip())).digest()


def _modern(ctx):
    """TLS 1.2 or newer. Apple's Python 3.9 is built with a LibreSSL that lacks minimum_version."""
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):
        ctx.options |= ssl.OP_NO_SSLv2 | ssl.OP_NO_SSLv3 | ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
    return ctx


def server_context(path):
    ctx = _modern(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER))
    ctx.load_cert_chain(path)
    return ctx


# ---------------------------------------------------------------- the pairing code

def make_code(fp, device_id, key):
    """fingerprint + device id + key. Whoever has the code is that device, so show it once."""
    raw = fp + bytes.fromhex(device_id) + base64.urlsafe_b64decode(key)
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode()


def read_code(code):
    """(fingerprint, device id, key) of a pairing code."""
    code = "".join((code or "").split())  # copied from a terminal it can hold a line break
    try:
        if not code.startswith(CODE_PREFIX):
            raise ValueError("prefix")
        raw = base64.b64decode(code[len(CODE_PREFIX):], altchars=b"-_", validate=True)
        if len(raw) != FINGERPRINT_BYTES + ID_BYTES + KEY_BYTES:
            raise ValueError("length")
    except ValueError:
        raise RuntimeError("That isn't a complete pairing code (it starts with %s). On the other machine: "
                           "Devices, Add a device." % CODE_PREFIX)
    fp, rest = raw[:FINGERPRINT_BYTES], raw[FINGERPRINT_BYTES:]
    return fp, rest[:ID_BYTES].hex(), base64.urlsafe_b64encode(rest[ID_BYTES:]).decode()


def new_id():
    return secrets.token_hex(ID_BYTES)


def new_key():
    return secrets.token_urlsafe(KEY_BYTES)


def proof(key, nonce, fp):
    """What a machine that knows `key` says about its own certificate (links from before 2.7)."""
    return hmac.new(key.encode("utf-8"), ("brumesse-certificate\n%s\n%s" % (nonce, fp.hex())).encode("utf-8"),
                    hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- the client

class PinnedConnection(http.client.HTTPConnection):
    """HTTPS to a machine whose certificate we already know. http.client connects before it sends the
    first byte of a request, so a wrong certificate stops everything here.

    With fingerprint=None any certificate is accepted and kept in `seen`: only for the proof that
    moves an old link over, which sends nothing but a random number."""

    def __init__(self, host, port, fingerprint, timeout):
        super().__init__(host, port, timeout=timeout)
        self.fingerprint, self.seen = fingerprint, None

    def connect(self):
        super().connect()
        ctx = _modern(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        ctx.check_hostname = False       # the fingerprint below says more than a name would
        ctx.verify_mode = ssl.CERT_NONE
        raw = self.sock
        try:
            self.sock = ctx.wrap_socket(raw)
        except OSError as e:  # ssl.SSLError and a timeout are OSErrors too
            raw.close()
            self.sock = None
            raise NotEncrypted("it answers, but not over an encrypted link (%s). Update Brumesse there to 2.7 or "
                               "newer" % (getattr(e, "reason", None) or e))
        self.seen = hashlib.sha256(self.sock.getpeercert(binary_form=True)).digest()
        if self.fingerprint is not None and not hmac.compare_digest(self.seen, self.fingerprint):
            self.close()
            raise WrongMachine("another machine answered there (its certificate isn't the one from the pairing "
                               "code), so nothing was sent. Check the address, or pair again if Brumesse was set up "
                               "anew on that machine")


# ---------------------------------------------------------------- the runner's socket

PLAIN_ANSWER = (b'{"error": "Links are encrypted now. Update Brumesse on the machine you are controlling from to 2.7 '
                b'or newer."}')


class RunnerServer(ThreadingHTTPServer):
    """Speaks TLS only. The handshake runs in the request's own thread, so a client that connects and
    says nothing holds up nobody else."""
    daemon_threads = True

    def __init__(self, address, handler_cls, identity_path):
        self.context = server_context(identity_path)
        super().__init__(address, handler_cls)

    def finish_request(self, request, client_address):
        request.settimeout(HANDSHAKE_TIMEOUT)
        try:
            first = request.recv(1, socket.MSG_PEEK)
            if first != b"\x16":  # every TLS connection starts with this byte
                return self._refuse_plain(request) if first else None
            tls = self.context.wrap_socket(request, server_side=True)
        except OSError:
            return None  # gone, too slow, or not TLS after all
        try:
            tls.settimeout(IDLE_TIMEOUT)
            self.RequestHandlerClass(tls, client_address, self)
        finally:
            tls.close()

    @staticmethod
    def _refuse_plain(request):
        """An older window sends plain HTTP. Tell it what to do; what it sent is dropped unread."""
        request.recv(65536)
        request.sendall(b"HTTP/1.0 426 Upgrade Required\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                        b"Connection: close\r\n\r\n%s" % (len(PLAIN_ANSWER), PLAIN_ANSWER))

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):  # a dropped connection is nothing to report
            super().handle_error(request, client_address)
