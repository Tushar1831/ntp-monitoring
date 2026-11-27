# Daily operational log

The service writes `NTP_<Hostname>_YYYYMMDD.log` in the configured log directory.
For example: `NTP_OFFICE-PC_20261127.log`. Hostname is the actual OS hostname,
consistent with the HTTPS status endpoint; the XML history filename override
does not change it.

The daily period starts at **00:01 local time** and ends just before 00:01 the next
day. Entries from 00:00:00 through 00:00:59 belong to the previous day's file.
The service checks the local date/time every second and creates the new file
without waiting for an NTP poll. Scheduling delays or unavailable storage can
delay creation; failures are reported and retried. If the machine is stopped or
asleep, the current period's file is created on startup/resume. Missed days are
not backfilled. Daylight-saving days can be 23 or 25 hours.

Files are append-only. Restarting the application appends to the existing file,
and a backward clock step can resume the corresponding older file without
truncating it. Old files are retained without deletion, compression or archiving.
The XML history entry cap does not trim these operational logs.

## Record format

Each line is a UTF-8 JSON object (JSON Lines), allowing both text viewing and
reliable parsing. Fields include `timestamp` (local ISO 8601 with UTC offset),
`host`, `event`, `status`, and event-specific details. Newlines in error text are
escaped so one event always occupies one line.

Events include:

- `NTPCheckStarted`: server and primary/fallback role.
- `TimeCheck`: measured offset/delay and adjustment result/reason.
- `TimeAdjustment`: successful correction amount and target time, or a failed
  request and error. Success means the OS accepted the adjustment, not an
  independent accuracy measurement.
- `ConnectionLost`, `ResponseRejected`, `ConnectionRestored`, and
  `AllServersUnreachable`: server failures, rejected replies and recovery.
- `MonitorCycle`: unexpected cycle errors.
- `XMLGeneration`: success/failure, destination path, and any write error for
  daily XML history, the per-host status XML and `ntpstatus.xml`.

The live `ntpstatus.xml` snapshot refreshes about once per second; each disk
generation is recorded, so operational files may contain over 86,400 lines per
day. HTTP reads do not create extra XML-file-generation records. Plan disk space
accordingly; these files have no automatic retention limit.

If the log destination itself is unavailable, the application reports that error
through its existing platform diagnostics (Windows service debug log or Linux
journal). It cannot record into an unavailable destination and does not backfill
those missed records. A log failure does not falsely report that a successful
clock adjustment failed.

## Relationship to XML files

This operational `.log` file complements the existing XML output:

- `YYYY-MM-DD_<workstation>.xml`: history used by the desktop, still split at
  local midnight for compatibility.
- `<workstation>_ntpstatus.xml`: latest detailed cycle result.
- `ntpstatus.xml`: consumer-facing status also served at
  `https://localhost/ntpstatus.xml`.

No existing XML files are renamed or removed. The desktop's XML & diagnostics
tab identifies the new operational filename and rollover time.
