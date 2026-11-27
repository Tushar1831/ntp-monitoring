from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from ntp_client.daily_log import DailyLog, log_filename
from ntp_client.xml_logger import XmlLogger
from ntp_client.status_endpoint import StatusPublisher


class DailyLogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.log = DailyLog(self.directory, 'TEST-PC')

    def test_rollover_boundary_and_year_transition(self):
        for hour, minute, second, date in [(0, 0, 0, '20261231'), (0, 0, 59, '20261231'),
                                           (0, 1, 0, '20270101'), (23, 59, 59, '20270101')]:
            when = datetime(2027, 1, 1, hour, minute, second, tzinfo=timezone(timedelta(hours=11)))
            self.assertEqual(log_filename('TEST-PC', when), f'NTP_TEST-PC_{date}.log')

    def test_worker_creates_new_file_at_0001_without_polling(self):
        before = datetime(2026, 11, 27, 0, 0, 59, tzinfo=timezone.utc)
        after = before + timedelta(seconds=1)
        with patch('ntp_client.daily_log.local_now', return_value=before):
            self.log.record('NTPCheckStarted', 'started')
            old = self.log.current_path()
        original = old.read_bytes()
        logger = XmlLogger(str(self.directory), 'TEST-PC', event_log=self.log)
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch('ntp_client.daily_log.local_now', side_effect=[before, after]), \
                patch.object(logger, 'ensure_daily_file'):
            logger._rotation_loop(stop)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual((self.directory / 'NTP_TEST-PC_20261127.log').read_bytes(), b'')

    def test_restart_appends_and_escaping_preserves_one_record_per_line(self):
        self.log.record('failure', 'failure', error='line1\nline2 <xml>')
        DailyLog(self.directory, 'TEST-PC').record('recovery', 'success')
        lines = self.log.current_path().read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])['error'], 'line1\nline2 <xml>')
        self.assertEqual(json.loads(lines[1])['event'], 'recovery')

    def test_concurrent_writers_preserve_complete_records(self):
        workers = [threading.Thread(target=lambda i=i: self.log.record('check', 'success', index=i))
                   for i in range(20)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        entries = [json.loads(line) for line in self.log.current_path().read_text().splitlines()]
        self.assertEqual({entry['index'] for entry in entries}, set(range(20)))

    def test_dst_repeated_hour_and_backward_clock_append_same_file(self):
        for hours in (11, 10):
            with patch('ntp_client.daily_log.local_now', return_value=datetime(
                    2026, 4, 5, 2, 30, tzinfo=timezone(timedelta(hours=hours)))):
                self.log.record('check', 'success')
        entries = [json.loads(line) for line in (self.directory / 'NTP_TEST-PC_20260405.log').read_text().splitlines()]
        self.assertEqual(len(entries), 2)
        self.assertTrue(entries[0]['timestamp'].endswith('+11:00'))
        self.assertTrue(entries[1]['timestamp'].endswith('+10:00'))

    def test_storage_failure_falls_back_to_operational_diagnostics(self):
        self.log.directory = self.directory / 'file'
        self.log.directory.write_text('not a directory')
        with self.assertLogs('ntp_monitor', level='ERROR'):
            self.assertFalse(self.log.record('test', 'failure'))

    def test_xml_generation_success_and_failure_are_logged(self):
        logger = XmlLogger(str(self.directory), 'TEST-PC', event_log=self.log)
        publisher = StatusPublisher(dict(log_directory=str(self.directory)), 'TEST-PC', event_log=self.log)
        logger.log_entry('TimeCheck', 'success', sync_status='applied', applied_correction_ms=20)
        publisher.write_file()
        with patch('ntp_client.xml_logger.os.replace', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                logger.log_entry('TimeCheck', 'success')
            with self.assertRaises(PermissionError):
                publisher.write_file()
        entries = [json.loads(line) for line in self.log.current_path().read_text().splitlines()]
        generated = [e for e in entries if e['event'] == 'XMLGeneration']
        self.assertEqual([e['status'] for e in generated], ['success', 'success', 'failure', 'failure'])
        self.assertEqual(entries[0]['AppliedCorrectionMilliseconds'], '20.000')
