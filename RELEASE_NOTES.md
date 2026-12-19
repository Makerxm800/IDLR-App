# IDLR App v2.1.0

Tabs and toggles remade, a Windows portable build, and a round of
"that doesn't make sense" fixes. Every existing feature is kept, and all
past versions stay available.

## What's new

- **Tabs and toggles, remade** — Download/History, the History filters and
  every settings switch rebuilt as one set: bigger switches that show their
  state at a glance, sliding tab selection, smoother buttons and lower
  sections, with Calm Motion and reduced-motion still respected.
- **Windows portable** — `IDLR-App-Portable.zip`: unzip anywhere and run it,
  no installation. Your account, history and settings travel in the
  `IDLR-Data` folder beside the exe. Portable updates are manual: download
  the new zip and replace the folder (keep `IDLR-Data`).
- **Honesty fixes** — the fake password reveal is gone (IDLR never stored
  your password), Reset defaults says what it actually resets, What's New
  waits until you're in the app instead of covering sign-in, and saved
  settings are validated before they're trusted.
- **Linux .deb actually ships** — it was built every release but never
  copied into the published assets. It is now.

## Downloads

- Windows installer: `IDLR-App-Setup.exe`
- Windows portable: `IDLR-App-Portable.zip`
- Linux: AppImage and `.deb`
- macOS: DMG (right-click → Open the first time; builds are not
  Apple-notarized)

If security software flags a file, keep it quarantined; do not restore it or
add an antivirus exclusion. See the safe-alert guidance in the repository.
