# XML output contract

The additional consumer-facing `NTPStatus` document is described in
[local HTTPS status](https-status.md), available at `https://localhost/ntpstatus.xml`
and as `ntpstatus.xml` in the log directory. It does not replace either format below.

The application writes both files in the configured `log_directory` (the supplied
config uses `./logs`, relative to the config file). This resolves the draft BRD's
snapshot/history ambiguity by providing both; stakeholder sign-off is still needed.

- `<workstation>_ntpstatus.xml`: one current-cycle snapshot, replaced after every
  completed cycle, including fallback, monitoring-only operation, clock-setting
  failure, and total outage. It does not rotate or accumulate history.
- `YYYY-MM-DD_<workstation>.xml`: daily event history, covering one local calendar
  day. The service creates the new file at midnight (checked every second), even
  between NTP polls. Old files are retained without archiving. The entry cap still
  applies within each file. Existing field names and root remain unchanged.

The versioned snapshot schema is [ntp-status-v1.xsd](../schemas/ntp-status-v1.xsd).
Consumers should check `schemaVersion`, `status`, `SyncStatus`, and freshness of
`CurrentSystemTime`; the presence of a file alone does not imply synchronization.
No XML namespace is used. All snapshot elements are always present in schema order.
Unavailable values use empty elements, never a fabricated IP or zero offset.

| BRD field | Snapshot element and meaning |
|---|---|
| FR-22a host | `WorkstationName`: configured override or detected hostname |
| FR-22b endpoint IP | `IPAddress`: local IPv4 address selected for the successful NTP socket, not the server IP |
| FR-22c time source | `PrimaryNTPServer`: configured primary; `ActiveNTPServer` and `ActiveServerRole`: source used this cycle |
| FR-22d system time | `CurrentSystemTime`: local ISO 8601 timestamp with UTC offset at snapshot construction, after any attempted adjustment |
| FR-22e correction | `AppliedCorrectionMilliseconds`: signed correction accepted by the OS this cycle, zero when skipped/failed |

`MeasuredOffsetMilliseconds` is separate from correction applied. `SyncStatus`
is `applied`, `skipped`, or `failed`; `SyncReason` explains why, using the values
in the README. `Message` includes clock-setting errors. OS acceptance does not
prove independently measured accuracy or the exact step after API rounding/latency.
The correction is for this cycle, not a carried-forward value from an older sync.

`SecondaryNTPServer` is empty when unconfigured. If no usable source exists,
`ActiveNTPServer`, `ActiveServerRole`, `MeasuredOffsetMilliseconds`, and `IPAddress`
are empty; `IPAddressSource` is `unavailable`. On a successful query it is
`ntp_socket`. This explicitly reports missing information during an outage rather
than guessing among interfaces or carrying forward an old address.

`Attempts/Attempt` records each query in order, with `status`, `Server`,
`ServerRole`, `Reason` (`usable_response`, `invalid_response`, or `query_failed`),
and `Message`. A successful query can still be followed by a failed clock set.
The root `status` is `failure` if no usable time was obtained or clock setting
failed; otherwise it is `success`. Monitoring-only cycles can therefore be
successful while `SyncStatus` is `skipped`.

Each file is replaced atomically, but the pair is not a transaction. A filesystem
error or unexpected exception can prevent snapshot publication; the old snapshot
remains, so consumers must detect stale timestamps. History is written first.
Snapshots and event logs are not tamper-evident. Daily rotation applies only to
history. Neither format implements centralized collection or retention by age.

History `Entry/@timestamp` also uses local time with an explicit UTC offset.
The filename date and entry timestamp come from the same captured instant so
an entry cannot be assigned to yesterday simply by crossing midnight during a
write. Repeated daylight-saving hours are distinguished by their offsets.
Older UTC timestamps remain valid and are not rewritten. The XSD `xs:dateTime`
already supports offsets, so the schema remains version 1.0.

An existing `log_rotation: none` configuration now uses daily files automatically.
Legacy log files are preserved but the desktop reads today's new filename.
If the machine is off or suspended at midnight, creation occurs on resume/start;
no empty files are backfilled for days when monitoring was not running.
