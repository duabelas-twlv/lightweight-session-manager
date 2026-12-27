# Lightweight Session Manager

A small, local session restoration utility for Cinnamon on X11. It restores supported applications, window layouts, workspaces and selected folder contexts after login. It is not a full desktop checkpoint or document recovery system.

Tested on Linux Mint 22.3 Cinnamon X11. Other desktops and Wayland are not validated. No sudo, network,
swap, kernel, Cinnamon source or GSettings changes by installer/switch.

## Upgrade from the verified v0.4.0 (recommended)

Extract into a NEW folder and run from that folder:

    sha256sum -c SHA256SUMS
    /usr/bin/python3 -B switch_version.py upgrade
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py status

Proceed only after all checksums pass. Expected Version: 1.0.0, Installed: True,
Autostart: True, Daemon running: True. The existing daemon/tray are restarted
without restoring apps in this login; do not run the switch during logout or
while a restart is pending. If frozen because a restart was canceled, resume
before switching. The switch accepts only exact packaged v0.4.0/v1.0.0 and
expected owned autostart. It preserves snapshot formats, pins, Nemo opt-in,
normal/safe shell selection and pause state. Normal automatic capture may
refresh snapshots after the daemon starts. No reboot is needed for upgrade.

Confirm the tray appears, status is correct and Save Session Now works.
At your next normal restart verify the existing restore behavior. No need to
repeat the whole UAT. If the switch reports a busy daemon, let it stop then
retry; if it reports a failed daemon after rollback, log out/in and check status.

## Fresh install only (not for existing v0.4.0)

Prerequisites: same X11 desktop, /usr/bin/python3, wmctrl, xprop, xrandr,
Python GI with Gtk 3 for the tray (optional tray; core remains available).
No dependencies are installed automatically.

    /usr/bin/python3 -B Lightweight-Session-Manager-v1.0.0.py install
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py status

Nemo automatic path detection is optional; it exposes full paths in Nemo window
titles. To enable it on a new installation only, explicitly opt in:

    gsettings set org.nemo.preferences show-full-path-titles true
    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py nemo-title-enable

Existing opt-in is preserved by upgrade; no need to repeat those commands.
Nemo Home fallback is not guaranteed to identify the original folder;
unrecognized paths fall back under the existing safe rules.

## Everyday use

Tray: Save Session Now, Restart & Restore, Restart Fresh, Pause/Resume,
Session Status, Use normal Bash / Use safe shell. Save documents before restart.
Browser tab recovery depends on browser settings, not on LSM storing URLs.
No arbitrary command line or SSH replay. Normal Bash opt-in runs your own
startup files; safe shell does not. No individual Nemo tab restoration.

## Rollback (retains existing compatible state)

From this extracted folder:

    /usr/bin/python3 -B switch_version.py rollback

Check status: Version: 0.4.0. Upgrade again with the upgrade action if desired.
If installed source is modified or another version, the switch refuses it.
Keep this package locally for rollback.

## Uninstall (no sudo)

    /usr/bin/python3 -B ~/.local/share/lightweight-session-manager/session_manager.py uninstall

This retains session data locally. Use uninstall --purge instead to remove
saved snapshot, layout, context, pins and preference files. Small state
directory/lock/stop files can remain. If you changed Nemo full-path preference
yourself, revert it manually if desired:

    gsettings set org.nemo.preferences show-full-path-titles false

## Validation and limitations

The runtime is based on v0.4.0, which passed functional testing on Linux Mint 22.3 Cinnamon X11. v1.0.0 installation and daemon startup were verified on the target desktop; its subsequent reboot was not independently verified. Two short local benchmarks showed low CPU usage and structurally valid sampled snapshots. Memory use varies, particularly with GTK3. Long-duration stability, crash recovery, suspend/resume and other distributions are not certified. The tray has no watchdog; next login restores normal startup.

## Privacy and safety

No network service or telemetry is included. Local state can contain absolute folder paths and window geometry; do not upload it or unreviewed terminal output. Nemo full-path titles may expose folder names in screenshots. Save open documents before restarting. Normal Bash runs your own startup files. Review the code before installing.

Optional local benchmark:

    /usr/bin/python3 -B LSM-Phase5-Benchmark.py

This included benchmark checks exact v1.0.0; the older standalone benchmark
checks v0.4.0 and would report different after upgrade. It only reads local
metadata, prints aggregate counts, and does not trigger restart or crash.

Automated test command (optional, run as normal user in extracted folder):

    /usr/bin/python3 -B -m unittest discover -p 'test_*.py'

## License

Licensed under the [MIT License](LICENSE). Copyright (c) 2026 Dua Belas (TWLV).
