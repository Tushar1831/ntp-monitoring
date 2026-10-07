import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from ntp_client.xml_logger import XmlLogger


class XmlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name) / 'logs'
        self.logger = XmlLogger(str(self.directory), 'host-test')

    def entries(self):
        return ET.parse(self.logger.current_log_path()).getroot().findall('Entry')

    def test_creates_directory_and_serializes_fields(self):
        self.logger.log_entry('TimeCheck', 'success', server='time.test',
                              server_role='primary', offset_ms=-1.25,
                              roundtrip_ms=2.5, stratum=2, clock_synced=False,
                              message='a < b & c')
        root = ET.parse(self.logger.current_log_path()).getroot()
        self.assertEqual(root.attrib['workstation'], 'host-test')
        entry = root.find('Entry')
        self.assertEqual(entry.attrib['event'], 'TimeCheck')
        self.assertIsNotNone(datetime.fromisoformat(entry.attrib['timestamp']).tzinfo)
        expected = {'Server': 'time.test', 'ServerRole': 'primary',
                    'OffsetMilliseconds': '-1.250', 'RoundtripMilliseconds': '2.500',
                    'Stratum': '2', 'ClockSynced': 'false', 'Message': 'a < b & c'}
        self.assertEqual({child.tag: child.text for child in entry}, expected)

    def test_history_survives_new_logger_instance(self):
        self.logger.log_entry('ConnectionLost', 'failure')
        XmlLogger(str(self.directory), 'host-test').log_entry('TimeCheck', 'success')
        self.assertEqual([e.attrib['event'] for e in self.entries()],
                         ['ConnectionLost', 'TimeCheck'])

    def test_corrupt_log_preserved(self):
        path = Path(self.logger.current_log_path())
        path.write_text('<broken', encoding='utf-8')
        self.logger.log_entry('TimeCheck', 'success')
        backups = list(self.directory.glob('*.corrupt.*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), '<broken')
        self.assertEqual(len(self.entries()), 1)

    def test_failed_replace_preserves_previous_xml(self):
        self.logger.log_entry('TimeCheck', 'success')
        path = Path(self.logger.current_log_path())
        before = path.read_bytes()
        with patch('ntp_client.xml_logger.os.replace', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.logger.log_entry('ConnectionLost', 'failure')
        self.assertEqual(path.read_bytes(), before)

    def test_unwritable_output_reports_error(self):
        with patch('builtins.open', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.logger.log_entry('TimeCheck', 'success')

    def test_daily_rotation_changes_filename(self):
        self.logger.rotation = 'daily'
        with patch('ntp_client.xml_logger.local_now') as clock:
            clock.return_value = datetime(2026, 9, 25)
            first = self.logger.current_log_path()
            clock.return_value = datetime(2026, 9, 26)
            second = self.logger.current_log_path()
        self.assertEqual(Path(first).name, '2026-09-25_host-test.xml')
        self.assertEqual(Path(second).name, '2026-09-26_host-test.xml')

    def test_retention_preserves_entries_below_cap(self):
        self.logger.max_entries = 4
        for index in range(3):
            self.logger.log_entry('TimeCheck', 'success', message=str(index))
        self.assertEqual([e.findtext('Message') for e in self.entries()], ['0', '1', '2'])

    def test_midnight_creates_file_without_poll_and_preserves_yesterday(self):
        before = datetime(2026, 10, 7, 23, 59, 59, tzinfo=timezone(timedelta(hours=2)))
        after = before + timedelta(seconds=1)
        with patch('ntp_client.xml_logger.local_now', return_value=before):
            old = Path(self.logger.log_entry('TimeCheck', 'success'))
        original = old.read_bytes()
        from unittest.mock import Mock
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch('ntp_client.xml_logger.local_now', side_effect=[before, after]):
            self.logger._rotation_loop(stop)
        new = self.directory / '2026-10-08_host-test.xml'
        self.assertTrue(new.exists())
        self.assertEqual(ET.parse(new).getroot().findall('Entry'), [])
        self.assertEqual(old.read_bytes(), original)
        with patch('ntp_client.xml_logger.local_now', return_value=after):
            self.logger.log_entry('TimeCheck', 'success')
            self.logger.ensure_daily_file()
        self.assertEqual(len(ET.parse(new).getroot().findall('Entry')), 1)

    def test_local_timestamp_and_filename_share_one_instant(self):
        for hours in (-2, 2, 11):
            local = datetime(2026, 10, 7, 0, 0, 0, tzinfo=timezone(timedelta(hours=hours)))
            with patch('ntp_client.xml_logger.local_now', return_value=local) as clock:
                path = self.logger.log_entry('TimeCheck', 'success')
                clock.assert_called_once_with()
                self.logger.write_status('primary', None, [], 'success', 'primary', 'primary',
                                         '192.0.2.1', 0, dict(status='skipped', reason='disabled', applied_ms=0))
            self.assertEqual(Path(path).name, '2026-10-07_host-test.xml')
            stamp = ET.parse(path).getroot().findall('Entry')[-1].get('timestamp')
            self.assertEqual(stamp, local.isoformat(timespec='milliseconds'))
            self.assertEqual(ET.parse(self.logger.current_status_path()).findtext('CurrentSystemTime'), stamp)

    def test_repeated_hour_keeps_one_file_with_distinct_offsets(self):
        for offset in (11, 10):
            with patch('ntp_client.xml_logger.local_now', return_value=datetime(
                    2026, 4, 5, 2, 30, tzinfo=timezone(timedelta(hours=offset)))):
                path = self.logger.log_entry('TimeCheck', 'success')
        entries = ET.parse(path).getroot().findall('Entry')
        self.assertEqual(len(entries), 2)
        self.assertTrue(entries[0].get('timestamp').endswith('+11:00'))
        self.assertTrue(entries[1].get('timestamp').endswith('+10:00'))

    def test_rotation_retries_after_storage_error(self):
        from unittest.mock import Mock
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch.object(self.logger, 'ensure_daily_file', side_effect=[OSError('offline'), 'ok']) as ensure, \
                self.assertLogs('ntp_monitor', level='ERROR'):
            self.logger._rotation_loop(stop)
        self.assertEqual(ensure.call_count, 2)

    def test_rotation_worker_stops_with_service_context(self):
        import threading
        started = threading.Event()
        stopped = threading.Event()
        def worker(stop):
            started.set()
            stop.wait(2)
            if stop.is_set():
                stopped.set()
        with patch.object(self.logger, '_rotation_loop', side_effect=worker):
            with self.logger.daily_files():
                self.assertTrue(started.wait(1))
            self.assertTrue(stopped.is_set())

    def test_retention_removes_only_oldest_above_cap(self):
        for index in range(4):
            self.logger.log_entry('TimeCheck', 'success', message=str(index))
        self.logger.max_entries = 4
        self.logger.log_entry('TimeCheck', 'success', message='4')
        self.assertEqual([e.findtext('Message') for e in self.entries()], ['1', '2', '3', '4'])
