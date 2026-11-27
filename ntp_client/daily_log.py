"""Append-only per-host operational log, rolled at 00:01 local time."""
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import threading


def local_now():
    return datetime.now().astimezone()


def log_filename(host, when):
    day = (when - timedelta(minutes=1)).date()
    return f'NTP_{host}_{day:%Y%m%d}.log'


class DailyLog:
    def __init__(self, directory, host):
        self.directory = Path(directory)
        self.host = host
        self.lock = threading.Lock()

    def current_path(self, when=None):
        return self.directory / log_filename(self.host, when if when is not None else local_now())

    def ensure_daily_file(self):
        with self.lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.current_path()
            # Opening in append mode preserves files across restarts and clock steps.
            with path.open('a', encoding='utf-8'):
                pass
            return path

    def record(self, event, status, **details):
        """A logging error must not turn a successful OS clock adjustment into failure."""
        with self.lock:
            now = local_now()
            entry = dict(timestamp=now.isoformat(timespec='milliseconds'), host=self.host,
                         event=event, status=status, **details)
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                with self.current_path(now).open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(entry, ensure_ascii=True) + '\n')
                return True
            except OSError:
                logging.getLogger('ntp_monitor').exception('Could not append operational log')
                return False
