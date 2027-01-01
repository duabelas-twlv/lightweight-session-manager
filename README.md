# Lightweight Session Manager

A lightweight, local session restoration utility for Cinnamon on X11. Reopen supported
applications after login, restore supported window layouts and workspaces, and recover
selected folder and terminal working-directory contexts.

**Version 1.1.0** · MIT License · Dua Belas (TWLV)

Validated on Linux Mint 22.3 Cinnamon X11. This is not a full memory checkpoint, document
recovery tool or browser session database. No sudo, network service, telemetry, swap,
kernel or Cinnamon source changes.

## What's new in 1.1.0

- Automatically discover eligible installed native desktop applications without manual registration.
- Restore eligible Chrome/Chromium web apps independently of ordinary browser windows.
- Friendly Cinnamon notifications and readable session status, with GTK dialog fallback.
- Request an orderly restart through Cinnamon's confirmation dialog rather than directly rebooting.
- Retain existing app restoration, core window layout/workspace handling, Nemo folder and terminal
  working-directory restoration. Discovered apps are restored by launch only; their layout,
  tabs, documents or media playback position are not individually reconstructed.

See [release notes](RELEASE_NOTES.md) for details and validation boundaries.

## Requirements

Linux Mint with Cinnamon X11; /usr/bin/python3, wmctrl, xprop, xrandr. Python GI with
GTK3 enables the optional tray; notify-send enables native notifications (GTK fallback
otherwise). No dependencies are installed automatically. Other desktops or Wayland are
not certified.

## Upgrade existing v1.0.0

Extract the release into a new folder, open Terminal in that folder, and run as your
normal desktop user:

    sha256sum -c SHA256SUMS && /usr/bin/python3 -B switch_version.py upgrade
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py status

The switch accepts exact v1.0.0 and the three v1.1.0 UAT builds (the first UAT reported
version 1.1.0, but is distinguished by source checksum). A current stable install
is a no-op. Modified source or unexpected autostart is refused. For v0.4.0, upgrade
using the original v1.0.0 release first.

Expected: Version 1.1.0, Installed/Autostart/Daemon running True, Discovery active.
The switch preserves local snapshots and preferences and starts the new daemon without
restoring apps during the current login. If startup fails, it attempts to restore the
exact former installed source and daemon, including UAT builds. Existing automatic
capture may update snapshots after the daemon starts. No reboot is needed for the switch.
Do not switch while logging out or restarting. If a previous restart was canceled
and the session is frozen, choose Resume automatic snapshots first.

## Fresh install (not for an existing installation)

    sha256sum -c SHA256SUMS && /usr/bin/python3 -B Lightweight-Session-Manager-v1.1.0.py install
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py status

Nemo title-based folder detection is opt-in because full path titles can expose folder
names in screenshots. If desired on a new install only:

    gsettings set org.nemo.preferences show-full-path-titles true
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py nemo-title-enable

An existing opt-in is preserved. No need to repeat the commands on upgrade.

## Everyday use

- Save Session Now captures supported apps and contexts. Automatic snapshots run in the background.
- Restart & Restore saves/freezes the session and opens Cinnamon's normal restart confirmation.
- Restart Fresh skips LSM restoration at the next login. If either restart is canceled, choose
  Resume automatic snapshots.
- Session Status displays the saved apps and discovery counts.
- Pause/Resume automatic snapshots preserves the last saved session while paused.
- Safe shell avoids Bash startup files; Normal Bash is opt-in and runs your own startup settings.

Save documents before restart. Browser tabs, login state, and documents remain the responsibility
of the respective application. Firefox's own previous windows and tabs setting may be needed.
LSM does not read or alter browser session files, cookies, credentials or preferences.

## How discovery works

Native discovery is limited to eligible root-owned installed launchers with validated executable
identity and matching X11 class or exact GTK desktop application identity. Chrome web apps need
a validated installed launcher with matching application ID/profile, accepted window identity
and browser executable. Ambiguous identities, shell/script launchers, extra arguments, unmatched
windows, unsupported packaging or non-restorable system popups are skipped. Not every installed
app will be supported. Existing identified windows block relaunch even where process identity
cannot be verified; the browser may separately reopen its own windows.

Discovery fingerprints are saved locally, not raw app IDs, profile names, URLs, window titles
or command lines. Local folder-context snapshots can contain absolute paths, so do not upload
session files or unreviewed logs. No arbitrary command replay. See [SECURITY.md](SECURITY.md).

## Rollback to the previous stable version, v1.0.0

    sha256sum -c SHA256SUMS && /usr/bin/python3 -B switch_version.py rollback
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py status

The previous stable source is bundled. Discovery state is ignored by v1.0.0; other compatible
state remains local. This manual rollback targets v1.0.0, not an old UAT build.
An automatic rollback after a failed switch restores the exact source that was installed
immediately before it. Keep the previous release package if needed.

## Uninstall

    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py uninstall

This retains local snapshots. Use uninstall --purge to remove saved state, including discovery
data; small lock/stop files may remain. If you previously enabled Nemo full-path titles yourself,
revert that user setting if desired:

    gsettings set org.nemo.preferences show-full-path-titles false

## Validation

    /usr/bin/python3 -B -m unittest discover -p 'test_*.py'
    /usr/bin/python3 -B LSM-Phase5-Benchmark.py --seconds 120 --interval 5

141 automated tests passed in the build environment. The stable runtime differs from tested UAT
revision 3 only in its version label (two occurrences). Target-device UAT reported successful
automatic Celluloid discovery/restore, application reopening including WhatsApp Web App, and
Firefox tab restoration without a manual recovery prompt. The new notification/status UI was
observed. The final live closed-app exclusion/duplicate check has not been reported; synthetic
regressions cover those cases. This is not a certification of crash recovery, repeated browser
restarts, memory growth or other desktop environments. The optional benchmark is read-only,
checks the exact stable source, and does not trigger a restart.

## License

[MIT License](LICENSE). Copyright (c) 2026 Dua Belas (TWLV).
