# Lightweight Session Manager v1.1.0

## Smarter session restoration

Version 1.1.0 extends session restoration beyond the original supported app list.
Eligible installed applications are recognized automatically without registration.

### Highlights

- Dynamic native application discovery using validated installed launchers and X11/GTK identity.
- Independently recognized Chrome/Chromium web apps, including legacy and profile-specific
  window identities.
- Human-friendly Cinnamon notifications and a clearer Session Status dialog.
- Orderly restart through Cinnamon's normal restart confirmation.
- Existing Nemo/Terminal context, core window/workspace restoration, pause/resume,
  safe/normal shell and local snapshot compatibility retained.

### Privacy and reliability

- Local-only operation; no network service or telemetry.
- No recording or replay of URLs, browser credentials or arbitrary application command lines.
- Installed launcher and process identity checks; ambiguous or unsupported apps are skipped.
- Existing matching windows prevent duplicate launches. Browser-native recovery remains
  independent from LSM and may reopen its own windows.
- No modifications to swap, kernel, Cinnamon source, browser preferences or session databases.

### Validation and known limits

141 automated tests passed, including identity matching, duplicate prevention,
closed-app snapshot removal, user notifications and upgrade/rollback scenarios.
On Linux Mint 22.3 Cinnamon X11, the user reported that newly opened Celluloid was
automatically detected and restored after reboot, apps reopened including WhatsApp Web App,
and Firefox restored tabs without requiring its manual session-recovery button.
The notification and status UI were observed on the target machine.
The final closed-app exclusion/duplicate live-restart check has not been reported.
Firefox tab recovery was observed successfully, not guaranteed on every restart.
No new benchmark figures are claimed for this release.

This release is not a full desktop checkpoint. Unsupported or ambiguous apps are not
guessed; layout restoration is limited to the legacy supported apps. Native application
tabs, documents and session recovery remain each application's responsibility.
Only Linux Mint Cinnamon X11 has been validated.

### Installation

Download and extract the package, verify SHA256SUMS and follow README.md.
Existing exact v1.0.0 and v1.1.0 UAT installs can upgrade without restarting the current
desktop session. Manual rollback to the previous stable v1.0.0 is included.

MIT License — Dua Belas (TWLV).
