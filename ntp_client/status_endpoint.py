"""Local-only HTTPS status, independent of the historical XML contract."""
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
from xml.etree import ElementTree as ET

LOG = logging.getLogger('ntp_monitor')


def atomic_write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.ntp-status-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class StatusPublisher:
    def __init__(self, config, host, event_log=None):
        self.config = config
        self.host = host
        self.event_log = event_log
        self.directory = Path(config.get('status_directory') or Path(config['log_directory']) / '.status')
        self.file_path = Path(config['log_directory']) / 'ntpstatus.xml'
        self.state_path = self.directory / 'last-adjustment.json'
        self.lock = threading.RLock()
        self.sample = None
        self.last_adjusted = None
        try:
            value = json.loads(self.state_path.read_text(encoding='utf-8'))['last_adjusted']
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError('Invalid last-adjustment time')
            datetime.fromtimestamp(value, timezone.utc)
            self.last_adjusted = value
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            LOG.warning('Last-adjustment state unavailable; reporting no previous adjustment')

    def record_adjustment(self, timestamp):
        with self.lock:
            self.last_adjusted = timestamp
            atomic_write(self.state_path, json.dumps({'last_adjusted': timestamp}).encode())

    def update(self, result, sync):
        with self.lock:
            # Preserve only an actually observed sample, never reload Pass after restart.
            self.sample = None if result is None or not {'monotonic_t4', 't4'} <= result.keys() else {
                'received': result['monotonic_t4'],
                'server_time': result['t4'] + result['offset_seconds'],
                'offset': result['offset_seconds'],
                'usable': sync['status'] != 'failed',
            }

    def render(self, wall=None, monotonic=None):
        wall = time.time() if wall is None else wall
        monotonic = time.monotonic() if monotonic is None else monotonic
        with self.lock:
            sample = self.sample
            server_time = ''
            passed = False
            freshness = self.config.get('check_interval_seconds', 300) + 2 * self.config.get('timeout_seconds', 5) + 15
            if sample is not None:
                age = monotonic - sample['received']
                if 0 <= age <= freshness:
                    estimated = sample['server_time'] + age
                    server_time = datetime.fromtimestamp(estimated).strftime('%Y-%m-%d %H:%M:%S')
                    tolerance = self.config.get('synchronization_tolerance_seconds', 0.5)
                    # Require both a measured in-tolerance sample and a current
                    # clock still consistent with that sample. A step alone is not proof.
                    passed = (sample['usable'] and abs(sample['offset']) <= tolerance
                              and abs(wall - estimated) <= tolerance)
            fields = {
                'HostName': self.host,
                'CurrentSystemTime': datetime.fromtimestamp(wall).strftime('%Y-%m-%d %H:%M:%S'),
                'CurrentNTPServerTime': server_time,
                'LastTimeAdjusted': (datetime.fromtimestamp(self.last_adjusted).strftime('%H:%M:%S')
                                     if self.last_adjusted is not None else ''),
                'TimeServerSynchronization': 'Pass' if passed else 'Fail',
            }
            root = ET.Element('NTPStatus')
            for name, value in fields.items():
                ET.SubElement(root, name).text = value
            return ET.tostring(root, encoding='utf-8', xml_declaration=True)

    def write_file(self):
        try:
            atomic_write(self.file_path, self.render(), mode=0o640)
        except Exception as error:
            if self.event_log is not None:
                self.event_log.record('XMLGeneration', 'failure', path=str(self.file_path), error=str(error))
            raise
        if self.event_log is not None:
            self.event_log.record('XMLGeneration', 'success', path=str(self.file_path))


def localhost_certificate(directory):
    # Imported only when HTTPS starts, but statically discoverable by PyInstaller.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    pem = directory / 'localhost.pem'  # Atomic combined key/cert avoids mismatched pairs.
    public = directory / 'localhost.crt'
    now = datetime.now(timezone.utc)
    if pem.exists():
        data = pem.read_bytes()
        certificate = x509.load_pem_x509_certificate(data)
        # Invalid/unreadable material fails clearly rather than silently replacing identity.
        key = serialization.load_pem_private_key(data, password=None)
        if key.public_key().public_numbers() != certificate.public_key().public_numbers():
            raise ValueError('localhost certificate and private key do not match')
        if certificate.not_valid_before_utc <= now and certificate.not_valid_after_utc > now + timedelta(days=30):
            exported = certificate.public_bytes(serialization.Encoding.PEM)
            if not public.exists() or public.read_bytes() != exported:
                atomic_write(public, exported, mode=0o644)
            return pem
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
                   .add_extension(x509.SubjectAlternativeName([
                       x509.DNSName('localhost'), x509.IPAddress(ipaddress.ip_address('127.0.0.1')),
                       x509.IPAddress(ipaddress.ip_address('::1'))]), critical=False)
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                   .sign(key, hashes.SHA256()))
    cert_bytes = certificate.public_bytes(serialization.Encoding.PEM)
    atomic_write(pem, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()) + cert_bytes)
    atomic_write(public, cert_bytes, mode=0o644)
    return pem


class LocalHTTPSServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, publisher, context, family=socket.AF_INET):
        self.address_family = family
        self.publisher = publisher
        self.context = context
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, StatusHandler)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        super().server_bind()

    def get_request(self):
        connection, address = self.socket.accept()
        connection.settimeout(3)
        try:
            # TLS handshake occurs in the bounded worker, not the accept loop.
            return self.context.wrap_socket(connection, server_side=True,
                                            do_handshake_on_connect=False), address
        except Exception:
            connection.close()
            raise

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class StatusHandler(BaseHTTPRequestHandler):
    server_version = 'NTPStatus'
    sys_version = ''

    def do_GET(self):
        self.reply()

    def do_HEAD(self):
        self.reply(head=True)

    def reply(self, head=False):
        port = self.server.server_address[1]
        allowed = {'localhost', '127.0.0.1', '[::1]'}
        allowed |= {f'{host}:{port}' for host in tuple(allowed)}
        if self.headers.get('Host', '').lower() not in allowed:
            self.send_error(421)
            return
        if self.path != '/ntpstatus.xml':
            self.send_error(404)
            return
        body = self.server.publisher.render()
        self.send_response(200)
        self.send_header('Content-Type', 'application/xml; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, format, *args):
        pass  # Do not turn localhost polling into an unbounded access log.


@contextmanager
def serve_status(publisher, enabled=True, port=443):
    """Own HTTPS and the live disk snapshot for exactly the service lifetime."""
    stop = threading.Event()
    context = None
    with ExitStack() as stack:
        if enabled:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            pem = localhost_certificate(publisher.directory)
            context.load_cert_chain(str(pem))
            for address, family in [('127.0.0.1', socket.AF_INET), ('::1', socket.AF_INET6)]:
                if family == socket.AF_INET6 and not socket.has_ipv6:
                    continue
                try:
                    server = LocalHTTPSServer((address, port), publisher, context, family)
                except OSError as error:
                    import errno
                    if family == socket.AF_INET6 and error.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                        LOG.warning('IPv6 loopback unavailable; localhost HTTPS uses IPv4')
                        continue
                    raise OSError(f'Cannot start HTTPS on {address}:{port}: {error}. '
                                  'Free port 443 or disable Local HTTPS status in Settings.') from error
                stack.callback(server.server_close)
                worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.2}, daemon=True)
                worker.start()
                stack.callback(worker.join, 5)
                stack.callback(server.shutdown)
        publisher.write_file()  # Replace a previous run's Pass before accepting new measurements.

        def maintain():
            renew_at = time.monotonic() + 3600
            while not stop.wait(1):
                try:
                    publisher.write_file()
                    if context is not None and time.monotonic() >= renew_at:
                        context.load_cert_chain(str(localhost_certificate(publisher.directory)))
                        renew_at = time.monotonic() + 3600
                except Exception:
                    LOG.exception('Could not refresh local status/certificate; retrying')

        maintenance = threading.Thread(target=maintain, name='ntp-https-status', daemon=True)
        maintenance.start()
        try:
            yield
        finally:
            stop.set()
            maintenance.join(timeout=5)
            publisher.update(None, {})
            try:
                publisher.write_file()
            except OSError:
                LOG.exception('Could not mark status stopped')
