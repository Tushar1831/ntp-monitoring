import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from xml.etree import ElementTree as ET

from ntp_client.status_endpoint import (StatusPublisher, LocalHTTPSServer,
                                        localhost_certificate, serve_status)


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = dict(log_directory=self.temp.name, status_directory=str(Path(self.temp.name) / 'private'),
                           check_interval_seconds=60, timeout_seconds=2, synchronization_tolerance_seconds=0.5)
        self.publisher = StatusPublisher(self.config, 'HOST<&>')

    def sample(self, offset=0.25, status='skipped'):
        self.publisher.update(dict(t4=1000, monotonic_t4=10, offset_seconds=offset), dict(status=status))

    def fields(self, wall=1000, monotonic=10):
        root = ET.fromstring(self.publisher.render(wall, monotonic))
        self.assertEqual(root.tag, 'NTPStatus')
        self.assertEqual([e.tag for e in root], ['HostName', 'CurrentSystemTime', 'CurrentNTPServerTime',
                                               'LastTimeAdjusted', 'TimeServerSynchronization'])
        return {e.tag: e.text or '' for e in root}

    def test_initial_status_fails_without_inventing_server_or_adjustment_time(self):
        fields = self.fields()
        self.assertEqual(fields['TimeServerSynchronization'], 'Fail')
        self.assertEqual(fields['HostName'], 'HOST<&>')
        self.assertEqual(fields['CurrentNTPServerTime'], '')
        self.assertEqual(fields['LastTimeAdjusted'], '')

    def test_tolerance_boundary_both_signs(self):
        for offset, expected in [(-0.5, 'Pass'), (0.5, 'Pass'), (-0.501, 'Fail'), (0.501, 'Fail')]:
            with self.subTest(offset=offset):
                self.sample(offset)
                self.assertEqual(self.fields()['TimeServerSynchronization'], expected)

    def test_current_server_time_advances_from_observed_sample(self):
        self.sample()
        fields = self.fields(1002, 12)
        self.assertEqual(fields['CurrentNTPServerTime'], datetime.fromtimestamp(1002.25).strftime('%Y-%m-%d %H:%M:%S'))
        self.assertEqual(fields['CurrentSystemTime'], datetime.fromtimestamp(1002).strftime('%Y-%m-%d %H:%M:%S'))
        self.assertEqual(fields['TimeServerSynchronization'], 'Pass')

    def test_outage_staleness_and_monotonic_reset_fail(self):
        self.sample()
        for monotonic in (9, 90):
            fields = self.fields(1080, monotonic)
            self.assertEqual(fields['TimeServerSynchronization'], 'Fail')
            self.assertEqual(fields['CurrentNTPServerTime'], '')
        self.publisher.update(None, {})
        self.assertEqual(self.fields()['TimeServerSynchronization'], 'Fail')

    def test_clock_jump_after_sample_fails(self):
        self.sample()
        self.assertEqual(self.fields(1060, 10)['TimeServerSynchronization'], 'Fail')

    def test_adjustment_is_not_proof_of_synchronization(self):
        self.sample(offset=1, status='applied')
        self.assertEqual(self.fields(1001, 10)['TimeServerSynchronization'], 'Fail')
        self.sample(offset=0.1)
        self.assertEqual(self.fields()['TimeServerSynchronization'], 'Pass')

    def test_failed_sync_cannot_pass_even_with_tolerable_offset(self):
        self.sample(status='failed')
        self.assertEqual(self.fields()['TimeServerSynchronization'], 'Fail')

    def test_last_adjustment_survives_restart_but_pass_does_not(self):
        self.publisher.record_adjustment(1000)
        self.sample()
        self.publisher = StatusPublisher(self.config, 'HOST')
        fields = self.fields()
        self.assertEqual(fields['LastTimeAdjusted'], datetime.fromtimestamp(1000).strftime('%H:%M:%S'))
        self.assertEqual(fields['TimeServerSynchronization'], 'Fail')

    def test_malformed_saved_state_is_not_fabricated(self):
        self.publisher.directory.mkdir()
        self.publisher.state_path.write_text('{bad')
        with self.assertLogs('ntp_monitor', level='WARNING'):
            self.publisher = StatusPublisher(self.config, 'HOST')
        self.assertEqual(self.fields()['LastTimeAdjusted'], '')

    def test_atomic_disk_snapshot_and_stop_failure(self):
        with serve_status(self.publisher, enabled=False):
            self.assertEqual(ET.parse(self.publisher.file_path).findtext('TimeServerSynchronization'), 'Fail')
            self.sample()
            with patch('ntp_client.status_endpoint.time.time', return_value=1000), \
                    patch('ntp_client.status_endpoint.time.monotonic', return_value=10):
                self.publisher.write_file()
            self.assertEqual(ET.parse(self.publisher.file_path).findtext('TimeServerSynchronization'), 'Pass')
        self.assertEqual(ET.parse(self.publisher.file_path).findtext('TimeServerSynchronization'), 'Fail')


class CertificateTests(unittest.TestCase):
    setUp = StatusTests.setUp
    # These checks require the bundled runtime dependency, installed from requirements.txt.
    def test_certificate_reuse_localhost_sans_and_private_permissions(self):
        from cryptography import x509
        pem = localhost_certificate(self.publisher.directory)
        first = pem.read_bytes()
        self.assertEqual(localhost_certificate(self.publisher.directory).read_bytes(), first)
        cert = x509.load_pem_x509_certificate(first)
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertIn('localhost', names.get_values_for_type(x509.DNSName))
        self.assertEqual({str(ip) for ip in names.get_values_for_type(x509.IPAddress)}, {'127.0.0.1', '::1'})
        self.assertEqual(cert.issuer, cert.subject)
        self.assertNotIn(b'PRIVATE KEY', (self.publisher.directory / 'localhost.crt').read_bytes())
        if os.name != 'nt':
            self.assertEqual(pem.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.publisher.directory.stat().st_mode & 0o777, 0o700)

    def test_live_https_validated_certificate_exact_path_and_no_directory_serving(self):
        pem = localhost_certificate(self.publisher.directory)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(pem))
        server = LocalHTTPSServer(('127.0.0.1', 0), self.publisher, context)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            trusted = ssl.create_default_context(cafile=str(self.publisher.directory / 'localhost.crt'))
            for path, expected in [('/ntpstatus.xml', 200), ('/', 404), ('/localhost.pem', 404),
                                   ('/../localhost.pem', 404)]:
                connection = http.client.HTTPSConnection('localhost', server.server_address[1], context=trusted, timeout=3)
                try:
                    connection.request('GET', path)
                    response = connection.getresponse()
                    body = response.read()
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                        self.assertEqual(ET.fromstring(body).findtext('TimeServerSynchronization'), 'Fail')
                finally:
                    connection.close()
            connection = http.client.HTTPSConnection('localhost', server.server_address[1], context=trusted, timeout=3)
            try:
                connection.request('GET', '/ntpstatus.xml', headers={'Host': 'attacker.example'})
                self.assertEqual(connection.getresponse().status, 421)
            finally:
                connection.close()
            now = time.time()
            self.publisher.update(dict(t4=now, monotonic_t4=time.monotonic(), offset_seconds=0), dict(status='skipped'))
            connection = http.client.HTTPSConnection('localhost', server.server_address[1], context=trusted, timeout=3)
            try:
                connection.request('GET', '/ntpstatus.xml')
                self.assertEqual(ET.fromstring(connection.getresponse().read()).findtext('TimeServerSynchronization'), 'Pass')
            finally:
                connection.close()
        finally:
            server.shutdown()
            thread.join(3)
            server.server_close()

    def test_certificate_renews_before_expiry(self):
        from cryptography import x509
        pem = localhost_certificate(self.publisher.directory)
        old = x509.load_pem_x509_certificate(pem.read_bytes())
        with patch('ntp_client.status_endpoint.datetime') as clock:
            clock.now.return_value = old.not_valid_after_utc - timedelta(days=10)
            localhost_certificate(self.publisher.directory)
        new = x509.load_pem_x509_certificate(pem.read_bytes())
        self.assertNotEqual(new.serial_number, old.serial_number)
        self.assertGreater(new.not_valid_after_utc, old.not_valid_after_utc)
        self.assertEqual(new.public_key().public_numbers(), old.public_key().public_numbers())

    def test_service_https_lifecycle_and_port_conflict(self):
        with serve_status(self.publisher, port=0):
            self.assertTrue(self.publisher.file_path.exists())
        # A real occupied loopback port must fail explicitly, not serve another application.
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', 0))
            occupied.listen()
            with self.assertRaisesRegex(OSError, 'Cannot start HTTPS'):
                with serve_status(self.publisher, port=occupied.getsockname()[1]):
                    self.fail('Expected a port conflict')
