# Local HTTPS XML status (1.2.0)

After **Save and start**, open **https://localhost/ntpstatus.xml** on the machine
running the monitor. No IIS, nginx, OpenSSL executable or separate Python install
is required for the packaged app. The service generates its own self-signed TLS
certificate. Port 443 must be free; if another service owns it, startup fails with
a diagnostic. Free that port or disable **Local HTTPS status** in Settings to run
monitoring without the endpoint. Closing the desktop window leaves HTTPS running.

The listener binds only to IPv4/IPv6 loopback, not LAN interfaces. Other computers
cannot access it through the monitored machine's address. Any local user can read
status through HTTPS; no credentials are required. Only GET/HEAD of
`/ntpstatus.xml` is served, with caching disabled; there is no file browser or
configuration/clock-setting API. Minimum TLS version is 1.2.

## XML contract

```xml
<?xml version='1.0' encoding='utf-8'?>
<NTPStatus>
  <HostName>OFFICE-PC</HostName>
  <CurrentSystemTime>2026-11-27 14:30:00</CurrentSystemTime>
  <CurrentNTPServerTime>2026-11-27 14:30:00</CurrentNTPServerTime>
  <LastTimeAdjusted>14:20:05</LastTimeAdjusted>
  <TimeServerSynchronization>Pass</TimeServerSynchronization>
</NTPStatus>
```

- HostName is the OS hostname, not the history filename override.
- Both date/time fields use the host's local time in `YYYY-MM-DD HH:MM:SS`.
  This consumer-specific format has no timezone suffix; existing audit XML keeps
  its explicit timezone offsets. NTP calculations remain UTC-based.
- CurrentNTPServerTime estimates current server-aligned time from the latest valid
  NTP measurement (`T4 + offset`), advanced using monotonic elapsed time. HTTPS
  requests do not trigger extra NTP traffic. It is empty if no usable fresh sample
  exists. Fallback measurements use the fallback server.
- LastTimeAdjusted is the local **clock time** of the last successful adjustment
  made by this application, in `HH:MM:SS`. Hours are included because `MM:SS`
  would lose the hour. It is empty until an adjustment is observed. The underlying
  full timestamp is persisted across restarts. It does not track Windows Time,
  chrony, manual adjustments, or other tools. Use history XML to recover the date.
- Pass requires a valid fresh measurement within the configured
  `synchronization_tolerance_seconds` (default 0.5 seconds, inclusive, either
  direction), no correction failure/block for that measurement, and a current
  local clock still within that tolerance of the projected server time.
  This tolerance is separate from the minimum threshold for applying corrections.
- A successful clock-setting call does **not** prove synchronization: if its
  preceding measurement was outside tolerance, status remains Fail until a fresh
  measurement passes. Monitoring-only operation can Pass when within tolerance.
- Missing/rejected responses, failed/blocked corrections, or samples older than
  `check_interval_seconds + 2 * timeout_seconds + 15` report Fail. A service
  restart begins with Fail until a new measurement arrives. No old Pass is loaded.

The [schema](../schemas/ntp-local-status.xsd) describes this separate contract.
`<host>_ntpstatus.xml` and daily history remain available in their existing formats.
An additional `ntpstatus.xml` is written to the configured log directory on each
poll, then refreshed approximately every second while the service runs. HTTP
generates a fresh view at request time. Graceful shutdown writes Fail; if the
process crashes, the disk file can remain stale. Prefer HTTPS for live status:
after a crash its connection fails until recovery, rather than serving a cached
disk Pass. Do not host the disk file in another web server without freshness checks.

## Self-signed certificate and trust

The generated certificate covers `localhost`, `127.0.0.1`, and `::1`. The service
reuses it across restarts/reinstalls. It has one-year validity and is renewed when
less than 30 days remain, checked at startup and hourly while running. Renewal
requires clients that explicitly trust the old leaf certificate to trust the new
one. A badly incorrect system date can also cause certificate validity errors.

Default private state locations:

- Windows: `%ProgramData%\NTPClientMonitor\status`
- Installed Linux service: `/var/lib/ntp-monitor`
- Custom/source config: `status` beside the config file

`localhost.pem` contains the private key and certificate; keep it private.
`localhost.crt` contains only the public certificate and can be used for trust
configuration. `last-adjustment.json` holds the previous successful adjustment.
The application does not import certificates into OS/browser trust stores.

A browser initially shows a self-signed/untrusted certificate warning. For a
warning-free connection, an administrator must explicitly trust `localhost.crt`
in the certificate store used by that browser/client, following the organisation's
policy. Do not distribute or trust `localhost.pem`. Diagnostics show the directory;
certificate trust and firewall exceptions are not configured automatically.

For a technical acceptance check using the exported public certificate:

```sh
curl --cacert /var/lib/ntp-monitor/localhost.crt https://localhost/ntpstatus.xml
```

The packaged app bundles `cryptography` for certificate generation; users install
nothing extra. Source users install `requirements.txt`. Custom `status_directory`
values must remain local and access-restricted. On Linux, changing the default
requires matching directory permissions and systemd `ReadWritePaths` access.

## Verification

Automated tests cover XML shape/escaping, tolerance boundaries, stale/outage and
clock-step failures, persistent last-adjustment state, certificate identity/reuse,
real loopback HTTPS with certificate validation, path isolation, startup conflict
and service lifetime. Installer acceptance scripts also request the endpoint using
the public certificate. These scripts must run against newly built 1.2.0 installers
on Windows/Linux; successful source tests do not prove native packaging or browser
trust configuration.
