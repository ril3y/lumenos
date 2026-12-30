"""Bounded developer HTTPS and OpenSSH verification adapters.

Callers must obtain endpoint/key inputs from protected root policy, perform the
role/version checks, and retain/recheck that policy before staging an update.
No private key or system-wide CA configuration is used by these adapters.
"""
from contextlib import contextmanager
import fcntl
import os
import re
import signal
import ssl
import stat
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit

MAX_STATEMENT = 64 * 1024
MAX_SIGNATURE = 16 * 1024
MAX_SIGNERS = 128 * 1024
MAX_OUTPUT = 4096


class DeveloperError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DeveloperError(message)


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _sealed(raw):
    file = os.memfd_create('lumenos-public-signature-input', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        view = memoryview(raw)
        while view:
            count = os.write(file, view)
            require(count > 0, 'signature input short write')
            view = view[count:]
        os.fchmod(file, 0o444)  # Public bytes must remain readable after dropping root.
        fcntl.fcntl(file, fcntl.F_ADD_SEALS,
                    fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
        os.lseek(file, 0, os.SEEK_SET)
        yield file
    finally:
        os.close(file)


class Verifier:
    def __init__(self, *, tool='/usr/bin/ssh-keygen', tool_owner=0, timeout=5):
        self.tool, self.owner, self.timeout = tool, tool_owner, timeout

    def verify(self, raw, signature, signers, principal, namespace):
        for value, limit in [(raw, MAX_STATEMENT), (signature, MAX_SIGNATURE), (signers, MAX_SIGNERS)]:
            require(type(value) is bytes and 0 < len(value) <= limit,
                    'signature input exceeds its bounds')
        require(principal in ('lumenos-release', 'lumenos-development')
                and namespace in ('lumenos-update', 'lumenos-os-update',
                                  'lumenos-update-dev', 'lumenos-os-update-dev'),
                'signature role is invalid')
        require((principal == 'lumenos-development') == namespace.endswith('-dev'),
                'signature principal and namespace roles differ')
        try:
            before = os.stat(self.tool, follow_symlinks=False)
            require(stat.S_ISREG(before.st_mode) and before.st_uid == self.owner
                    and not before.st_mode & 0o022 and before.st_mode & 0o111,
                    'signature verifier tool is unsafe')
            with _sealed(signers) as allowed, _sealed(signature) as sig:
                ids = {'user': 65534, 'group': 65534, 'extra_groups': []} if os.geteuid() == 0 else {}
                result = subprocess.run([
                    self.tool, '-Y', 'verify', '-I', principal, '-n', namespace,
                    '-f', '/proc/self/fd/' + str(allowed), '-s', '/proc/self/fd/' + str(sig)],
                    input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}, pass_fds=(allowed, sig),
                    close_fds=True, timeout=self.timeout, **ids)
            require(_stamp(os.stat(self.tool, follow_symlinks=False)) == _stamp(before),
                    'signature verifier tool changed')
        except subprocess.TimeoutExpired as exc:
            raise DeveloperError('signature verifier timed out') from exc
        except OSError as exc:
            raise DeveloperError('signature verifier is unavailable') from exc
        require(result.returncode >= 0, 'signature verifier exited abnormally')
        require(result.returncode == 0, 'signature does not verify for the required role')
        require(len(result.stdout) <= MAX_OUTPUT, 'signature verifier output exceeds bounds')
        matches = re.findall(rb'(?<![A-Za-z0-9])SHA256:[A-Za-z0-9+/]{43}(?![A-Za-z0-9+/=])', result.stdout)
        require(len(matches) == 1, 'signature verifier did not identify one signer')
        return matches[0].decode('ascii')


class OptionalUnavailable(RuntimeError):
    """Only a missing optional object or a network deadline; never policy/TLS/I/O."""


class OptionalPayloadInvalid(OptionalUnavailable):
    def __init__(self, message, unreported_bytes=0):
        super().__init__(message)
        self.unreported_bytes = unreported_bytes


class TransferTimeout(DeveloperError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, _request, response, *_args, **_kwargs):
        response.close()
        raise DeveloperError('developer server redirects are refused')



@contextmanager
def _transfer_deadline(seconds):
    """Whole-transfer deadline for the standalone updater's main thread.

    A socket's per-read timeout cannot stop a peer that trickles headers or body.
    Never replace another caller's active alarm, and restore the original handler.
    """
    require(not any(signal.getitimer(signal.ITIMER_REAL)), 'developer transfer deadline timer is already in use')
    old = signal.getsignal(signal.SIGALRM)
    def expired(*_): raise TransferTimeout('developer download exceeded its deadline')
    try: signal.signal(signal.SIGALRM, expired)
    except ValueError as exc: raise DeveloperError('developer transfers require the updater main thread') from exc
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)

class HttpsTransport:
    """Only the approved origin and channel directory; private CA, no proxies.

    This does not make metadata authentic: the updater still verifies its exact
    signature, revision, manifest and payload digests. The check callback is a
    root-owned policy snapshot recheck, called around the bounded download.
    """
    def __init__(self, policy_module, endpoint, *, check=lambda: None, timeout=30, budget=600):
        require(type(budget) in (int,float) and 0<budget<=7200, 'developer transfer budget is invalid')
        self.budget = budget
        self.policy, self.endpoint, self.check, self.timeout = policy_module, endpoint, check, timeout
        parsed = urlsplit(endpoint.url)
        self.origin = (parsed.hostname, parsed.port or 443)
        self.prefix = parsed.path.rsplit('/', 1)[0] + '/'
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=endpoint.ca.pem)
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), _NoRedirect())

    def _url(self, value):
        try:
            value = self.policy.https_url(value)
        except self.policy.PolicyError as exc:
            raise DeveloperError('developer download URL is invalid') from exc
        parsed = urlsplit(value)
        require((parsed.hostname, parsed.port or 443) == self.origin
                and parsed.path.startswith(self.prefix),
                'developer download escaped its approved source')
        return value

    def chunks(self, url, limit, progress=None, *, optional=False):
        require(type(limit) is int and 0 < limit <= 4 * 1024 ** 3,
                'developer download limit is invalid')
        url = self._url(url)
        self.check()
        request = urllib.request.Request(url, headers={'User-Agent': 'lumenos-update-dev/1'})
        total = 0
        try:
            with _transfer_deadline(self.budget), self.opener.open(request, timeout=self.timeout) as response:
                require(response.status == 200, 'developer download did not return a complete response')
                while total <= limit:
                    chunk = response.read(min(1 << 18, limit + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if optional and total > limit:
                        raise OptionalPayloadInvalid('optional download exceeds its bound', len(chunk))
                    require(total <= limit, 'developer download exceeds its bounds')
                    if progress is not None:
                        progress(total)
                    yield chunk
        except (TransferTimeout, TimeoutError) as exc:
            if optional: raise OptionalUnavailable('optional download timed out') from exc
            raise DeveloperError(str(exc) if isinstance(exc, TransferTimeout) else 'developer HTTPS download timed out') from exc
        except DeveloperError:
            raise
        except urllib.error.HTTPError as exc:
            exc.close()
            if optional and exc.code in (404, 410):
                raise OptionalUnavailable('optional download is missing') from exc
            raise DeveloperError('developer HTTPS request was refused') from exc
        except urllib.error.URLError as exc:
            if optional and isinstance(exc.reason, TimeoutError):
                raise OptionalUnavailable('optional download timed out') from exc
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise DeveloperError('developer TLS verification failed; check CA, host name and clock') from exc
            raise DeveloperError('developer HTTPS download failed') from exc
        except OSError as exc:
            if optional: raise
            raise DeveloperError('developer HTTPS download failed') from exc
        self.check()

    def fetch(self, url, limit, progress=None):
        return b''.join(self.chunks(url, limit, progress))
