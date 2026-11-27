# Install and start NTP Client Monitor

These instructions are for end users and UAT testers. **No terminal commands,
Python installation, or build tools are needed.** Obtain a built installer from
your IT team; the repository ZIP is source code, not the installer.

## Windows

1. Download `ntp-monitor-1.2.0-windows-x64-setup.exe` from the release supplied by IT.
2. Double-click it and approve the Windows administrator prompt.
3. Follow the installation wizard. Leave **Open NTP Client Monitor to finish setup** selected.
4. In the welcome window, review the primary and fallback time servers and interval.
5. Leave **Adjust system clock** unchecked for monitoring-only UAT, or enable it
   when your test plan requires actual clock correction.
6. Choose **Save and start**. The window confirms that monitoring has started.
7. You may close the window. Monitoring continues in the background and starts at boot.

Reopen the application from the Start menu to change settings or view status.

## Local HTTPS status

With the service running, open **https://localhost/ntpstatus.xml** on that machine.
The app creates a self-signed certificate automatically; a browser trust warning
is expected unless your administrator trusts its public `localhost.crt` certificate.
The **XML & diagnostics** tab shows the certificate location. No separate web
server is needed. The endpoint is local-only and requires port 443 to be free.

Settings include **Local HTTPS status** (on by default) and **Pass tolerance**
(0.5 seconds by default). See [HTTPS status](https-status.md) for the fields,
certificate trust, and stale/failure behaviour.

## Logging and clock correction

Daily operational logs use `NTP_<Hostname>_YYYYMMDD.log` and roll at **00:01 local
time**. They include NTP checks, adjustments, errors and XML generation outcomes.
Entries in the first minute after midnight go to the previous day's operational
log. Old files are retained without archiving. See [daily log details](daily-operational-log.md).

History files are created daily at local midnight while monitoring runs, named
`YYYY-MM-DD_MachineName.xml` (for example `2026-10-07_OFFICE-PC.xml`). The service
checks for midnight every second, independently of the NTP polling interval.
Old files are retained without archiving. After shutdown or sleep, today's file
is created when monitoring resumes. Local calendar days can be 23 or 25 hours
at daylight-saving transitions. The configured history entry limit still applies
within each daily file; leave it blank for unlimited entries.

New XML timestamps use local machine time with an explicit UTC offset. The
separate `MachineName_ntpstatus.xml` file always contains the latest status.

Clock correction is disabled by default. If enabled, **Maximum automatic
correction (seconds)** defaults to five seconds in either direction. Larger
offsets are recorded but correction is blocked and shown as a failure with an
explanation. Review the clock and time source before raising the limit.

## Linux desktop

1. Obtain the DEB for Ubuntu 22.04+ or RPM for RHEL-compatible 9, both x86-64.
2. Double-click the package, choose Install in your desktop's package installer,
   and authenticate when requested.
3. Open **NTP Client Monitor** from your application menu and authenticate.
4. Complete the welcome window and choose **Save and start**.

A graphical package installer, desktop session and authentication agent must be
available. Desktop distributions differ: IT must validate these on the UAT image.
Headless servers need managed deployment and do not have this desktop workflow.

## If something goes wrong

- A settings error stays in the window; correct the indicated field and try again.
- If previous settings cannot be read, the welcome window lets you repair them.
  Saving preserves the previous file as a backup.
- If the service does not start, open **XML & diagnostics → View diagnostic details**.
  Use **Copy details** and send the result to IT. No terminal is needed.
- If the background service is missing, rerun the installer with administrator
  permission, reopen the app, and choose **Save and start** again.
- Cancelling first-run setup leaves monitoring stopped. Reopening the app resumes setup.
- Closing an already-configured app leaves the service running. Use Stop to stop it.

## UAT acceptance

- Install from the provided package with no development tools installed.
- Confirm fresh installation does not poll or change the clock before setup.
- Cancel setup, reopen the app, then complete Save and start.
- Test invalid fields and confirm the error can be resolved in the window.
- Confirm status/XML updates, fallback, start/stop, and settings changes.
- Close the app and reboot; confirm background monitoring resumes after completed setup.
- Test repair of invalid settings, access failures, and Copy details for support.
- Upgrade with existing settings and verify preservation; uninstall and verify retention.

Windows installer generation and target-desktop acceptance are release-team tasks.
Do not distribute a repository ZIP to testers as an application installer.
