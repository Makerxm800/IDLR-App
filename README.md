# ⚡ IDLR App — Internet Downloader

**Paste a link. Get the file.** YouTube, Spotify, TikTok, Instagram, Twitch, HLS streams and 1000+ more — downloaded straight to your PC. No ads or redirects. App history stays local; download requests connect to the selected service.

![Platform](https://img.shields.io/badge/Windows%20·%20Linux%20·%20macOS-desktop-ff2020)
![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![yt‑dlp](https://img.shields.io/badge/yt--dlp-latest-orange)

> **Current version: v2.3.0** — a native desktop app with a bundled media engine, plus an optional browser view you open on purpose.

### 📥 [Download for Windows](https://github.com/Makerxm800/IDLR-App/releases/latest/download/IDLR-App-Setup.exe) · [Windows portable (zip, no install)](https://github.com/Makerxm800/IDLR-App/releases/latest/download/IDLR-App-Portable.zip) · [All platforms (Linux · macOS)](https://github.com/Makerxm800/IDLR-App/releases/latest)

*Windows: 64-bit Intel/AMD (ARM laptops work via x64 emulation; no 32-bit build) — installer, or the portable zip: unzip anywhere and run it, data travels in the `IDLR-Data` folder beside the exe, updates are manual. Linux: AppImage + .deb. macOS: DMG (right-click → **Open** the first time — builds are not Apple-notarized).*

---

<p align="center"><img src="docs/screenshots/hero.png" alt="IDLR App v2.3.0 — paste a link, get the file" width="640"></p>

**Two views, one app.** The installed app is a native window with a sidebar: Download and History on top, Notifications, Info & help, Settings and your account below. If you prefer a browser, open **Settings → System → Browser URL → Open** — same accounts, same history, same downloads, responsive layout. It never opens by itself.

## 📸 Screenshots

**Download** — paste a link, pick mode/quality/format, done.

![IDLR Download tab](docs/screenshots/download.png)

**History** — search, star, re-download, show in folder, trash & restore.

![IDLR History tab](docs/screenshots/history.png)

**Settings** — Dark/Light/Device appearance plus optional styles, and switches that take effect the moment you flip them.

![IDLR Settings with themes and toggles](docs/screenshots/settings.png)

---

## ✨ What it does

- 🌐 **1000+ sites** via yt-dlp — video and audio, playlists included
- 🎵 **Spotify** tracks, albums & playlists via spotdl (YouTube match fallback)
- 🔍 **Instant link detection** — paste and the platform, mode and format set themselves
- 🖼️ **Preview before you download** — title, cover, duration; save cover art alone with one click
- 📂 **Show in folder** — every finished download opens right at the file
- 📋 **History that manages itself** — search, star ★, rename, re-download, trash & restore
- 🎨 **Dark / Light / Device + 9 optional styles (Aurum included) + Liquid Glass**, with a Calm Motion switch for accessibility
- 🌍 **22 languages** — English, Español (México), Español (España), Français, Deutsch, Português, Italiano, Nederlands, Polski, Українська, Русский, Türkçe, العربية (RTL), हिन्दी, বাংলা, اردو (RTL), Bahasa Indonesia, Tiếng Việt, ไทย, 日本語, 한국어 and 中文; switching is instant and remembered per account
- 🔤 **IDLR Sans + IDLR Mono** — IDLR's own cut of Space Grotesk + Space Mono (Florian Karsten / Colophon Foundry, SIL OFL), bundled with the app (no webfont service is contacted)
- 📊 **Real download stats** — downloaded/total size, speed, time left and elapsed from the engine's own numbers, with a smooth progress slider
- 👤 **Guest mode** — no account needed; data stays in `~/.idlr_app/` on your PC only
- 🔔 **In-app alerts** when downloads finish or fail — no browser permission needed
- 🚀 **Fast launch** — dark from the first frame, bundled IDLR fonts never block the window, the media engine warms up while the app opens

## 🧩 Supported platforms

| Platform | Video | Audio | Notes |
|----------|:-----:|:-----:|-------|
| YouTube  | ✅ | ✅ | Playlists supported |
| Spotify  | — | ✅ | MP3 / M4A / OPUS / FLAC |
| SoundCloud | — | ✅ | Auto-switches to Audio |
| TikTok · Instagram · Twitch · Vimeo · Facebook · Reddit · X · Dailymotion | ✅ | ✅ | Clips & VODs included |
| HLS / `.m3u8` streams | ✅ | ✅ | Non-DRM streams; merged via FFmpeg |
| Direct `.mp4/.mkv/.webm` files | ✅ | ✅ | Remuxed only if you pick another container |
| + 1000 more | ✅ | ✅ | yt-dlp generic extractor |

## 🖥️ Using it

1. **Paste a link** — the platform badge appears automatically.
2. **Pick Mode / Quality / Format** — or let auto-detect choose.
3. **Download Now** — live progress, speed and ETA in the app.
4. **Find it later in History** — search, star, rename, or **Show in folder**.
5. **Settings (gear)** — every switch takes effect immediately.

## ⚙️ Settings worth knowing

| Setting | What it does |
|---------|--------------|
| Appearance | Dark, Light, Device (follows your system), then optional Ocean, Sunset, Forest, Rosegold, Aurum, Neon, Matrix, Nord, Dracula — applied before first paint |
| Auto-detect URL | Paste sets Mode/Format for the platform; OFF = badge only |
| Download Thumbnail | Embeds cover art; OFF = faster, fewer FFmpeg errors |
| Full Playlist | One link downloads the whole playlist |
| Download Alerts | Bell notification when a job finishes or fails |
| Calm Motion | Minimises every animation, including the sidebar hovers |
| Language | 22 languages from the globe button or Settings → Interface; Arabic and Urdu are full RTL |
| Text size | Small / Normal / Large / Extra large for the whole app |
| Browser | Which installed browser opens links (system default, Chrome, Firefox, Brave, Opera, Safari) |
| Save folder | Where files land; click the path bar to change |
| Browser URL | Open or copy the optional browser view's local address |

## 🐛 Quick fixes

| Problem | Fix |
|---------|-----|
| YouTube `403` / `Sign in to confirm` | Settings → **Update yt-dlp**, retry. Age-restricted/DRM content can't be downloaded |
| Spotify fails | Link must be public; IDLR falls back to a YouTube match automatically |
| `No downloadable video found` | The page is login-walled, JS-only, or DRM-protected (e.g. Netflix) |
| ⚠ No FFmpeg | Install FFmpeg and restart IDLR — it re-checks before every download |
| App won't open | Check `~/.idlr_app/idlr.log`; Windows needs WebView2, Linux needs GTK 3 + WebKit2GTK 4.1 |
| Downloads never start | Use **Try again** once. If a security product flagged a helper, keep it quarantined and follow the [safe alert guidance](docs/antivirus.md) |
| App is flagged by Defender/SmartScreen | Do not run or whitelist the flagged file; see [safe alert guidance](docs/antivirus.md) |

---

## 🛠️ Build & develop

**Run from source** (Python 3.10+, Node.js LTS, Rust stable; Windows also needs VS C++ Build Tools):

```powershell
npm ci
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
npm run tauri -- dev          # native app in dev mode
python app.py --browser       # or just the browser UI + Flask API
```

**Test:** `python -m unittest discover -s tests` (157 tests; also runs on every PR, on all three OSes).

**Release:** `python scripts/set_version.py X.Y.Z`, add the What's New entry in `index.html` and a changelog entry below, then `git tag vX.Y.Z && git push origin vX.Y.Z`. The release workflow tests, builds Windows/Linux/macOS installers, and publishes updater artifacts signed with the Tauri updater key. Windows Authenticode signing is optional and requires a separately configured certificate. `python scripts/set_version.py --check` verifies all seven version files agree.

| To change… | Edit… |
|---|---|
| UI, layout, text, themes | `index.html` |
| Download logic, API | `app.py` |
| Native shell (commands, window, file actions) | `src-tauri/src/lib.rs` |
| Packaging & signing | `build.py` |
| Release pipeline | `.github/workflows/idlr-app-release.yml` |

<details>
<summary><strong>Packaging, signing & security alerts</strong></summary>

- The media worker and Spotify helper are bundled as private resources — the installed app needs **no Python installation**.
- FFmpeg is bundled once beside the helpers (not inside each), which is why the installer is ~148 MB instead of 235 MB.
- Windows helpers include version metadata. Authenticode signing is optional; it requires a code-signing certificate and does not guarantee that security software will accept a file.
- Updater packages are signature-verified by Tauri. Generate the key once with `npm run tauri -- signer generate -w "$env:USERPROFILE\.tauri\idlr-updater.key"`, keep the private key backed up, and add it as the `TAURI_SIGNING_PRIVATE_KEY` Actions secret (plus `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` if used).
- The macOS leg is best-effort: if its runner is unavailable, the release ships without a DMG and macOS installs simply take the next one.
- If security software flags IDLR, keep the file quarantined; do not restore it, disable protection, or create an exclusion. Follow the [safe alert guidance](docs/antivirus.md).

</details>

---

## 📜 Changelog

### v2.3.0 — no frozen launch, Appearance remade

- **No more "(Not Responding)" launch** — startup info no longer blocks the window while the packaged helper self-extracts: worker requests run off the main thread with hard timeouts and an honest 503/retry, version/basics are served natively and cached once the helper is warm, and the page asks once after first paint instead of stacking identical `/api/info` calls.
- **Appearance** — Dark, Light and Device first (Device follows the OS live), then Ocean, Sunset, Forest, Rosegold, Aurum (renamed from Premium; saved picks migrate), Neon, Matrix, Nord and Dracula as optional styles in one unseparated list. Every theme repaints cards, inset surfaces and both border weights; Light has real contrast (the white-to-pink hero gradient that washed it out now follows the theme).
- **Close buttons remade** — one clean visible × set (dialogs, popups, clear-search, notifications, toasts) with 36px-class hit areas, red hover, fade/scale motion only — no rotate/spin/morph/bounce. The settings gear is circular and no longer turns.
- **Shine only where it belongs** — the settings/theme hover sweep is removed; the remade Download Now button carries the app's only shine (Calm Motion off-switch included; progress shimmer unchanged). Heavy backdrop blur (24–32px) is trimmed to 10–14px and settings rows no longer blur.

### v2.2.0 — 22 languages, IDLR Sans, real stats

- **22 languages** — English, Español (México), Español (España), Français, Deutsch, Português, Italiano, Nederlands, Polski, Українська, Русский, Türkçe, العربية (RTL), हिन्दी, বাংলা, اردو (RTL), Bahasa Indonesia, Tiếng Việt, ไทย, 日本語, 한국어 and 中文. Instant switching from the globe button or Settings → Interface, remembered per account. What's New bodies and some long legal text remain English.
- **IDLR Sans + IDLR Mono** — IDLR's own cut of Space Grotesk + Space Mono (Florian Karsten / Colophon Foundry, SIL OFL 1.1, credited in `assets/fonts/LICENSE.txt`), bundled with the app; Google Fonts removed, no webfont service contacted.
- **Real download stats** — downloaded/total size, speed, time left, elapsed and fragments from the engine's own numbers, a smooth gliding progress slider, and an honest indeterminate state when the total is unknown.
- **Download options remade** — animated Video/Audio, quality and format groups with hover everywhere, a "What you get" summary, **Maximum** quality (best video + best audio merged; best source audio at max bitrate or lossless FLAC/WAV) and **Original (no re-encode)** formats.
- **Text size** (Small / Normal / Large / Extra large), working right-click menus, red text-selection highlight instead of browser blue, and a Browser chooser for opening links.

### v2.1.0 — remade tabs & toggles, Windows portable

- **Tabs and toggles, remade** — Download/History, the History filters and every settings switch rebuilt as one set: bigger switches that show their state at a glance, sliding tab selection, smoother buttons and lower sections, Calm Motion respected.
- **Windows portable build** — a no-install zip beside the installer; data travels in `IDLR-Data` next to the exe and portable updates are manual, honestly labelled.
- **Things that didn't make sense, fixed** — the fake password reveal is gone (IDLR never stored it), Reset defaults says what it actually resets, What's New waits until you're in the app, saved settings are validated, and the Linux .deb that was built but never published now ships.

### v2.0.15 — clearer History and privacy details

- **Consistent tab styling** — the main and History tabs now share a calmer red selection treatment.
- **History actions match their behavior** — bulk move-to-Trash is clearly labeled, scoped to Files, and empty states offer useful next steps.
- **History summaries follow the view** — counts and sizes now reflect the active tab and search.
- **Accurate network disclosures** — Info, Privacy, and Cookies explain local data storage and requests for downloads and updates; fonts are bundled locally.

### v2.0.14 — safer security-alert guidance

- **No advice to bypass antivirus** — the app and docs now say to keep flagged files quarantined, avoid exclusions, and report suspected false positives.
- **Clearer release signing details** — distinguishes signed Tauri updater artifacts from optional Windows Authenticode signing.

### v2.0.13 — cleaner themes, no more raw errors

- **Ten more themes** — Premium, Neon, Matrix, Nord and Dracula join idk, Light, Ocean, Sunset, Forest and Rosegold; `Reset defaults` now also puts the theme back to idk.
- **Spotify downloads never dump a traceback** — when the Spotify engine errors, IDLR falls back to a YouTube match instead of showing a raw failure screen.
- **Instant first paint** — fonts load in the background (they used to blank the window on slow networks), and the window is dark from its first frame.
- **The media engine warms up during launch** — its self-extraction used to be paid on your first click.
- **The sidebar grew up** — slim ghost rows with a white hover wash, a gentle press, and icons that answer (the bell rings, the gear turns).
- **Tab hover you can see**, and no more tooltip repeating the tab's own name.

### v2.0.12 — faster to open, calmer to look at

- **Instant first paint** — fonts load in the background (they used to blank the window on slow networks), and the window is dark from its first frame.
- **The media engine warms up during launch** — its self-extraction used to be paid on your first click.
- **The sidebar grew up** — slim ghost rows with a white hover wash, a gentle press, and icons that answer (the bell rings, the gear turns).
- **Tab hover you can see**, and no more tooltip repeating the tab's own name.

### v2.0.11 — the browser asks first, and the folder button exists

- **No more surprise browser window** at launch — the browser view is a button in Settings.
- **Show in folder works** — the native app finally answers `/api/reveal` (the "Unknown IDLR command." bug) and opens the real file.
- **HLS/movie downloads stop lying** — signed streams are detected, your quality choice is honoured, and a missing segment fails visibly instead of finishing with minutes missing.
- **Direct links keep your format** — audio mode stays audio; video remuxes only when asked.

<details>
<summary><strong>Older releases</strong></summary>

- **v2.0.10** — the folder buttons, notifications and switches all do what they say; path normalisation fixed the "not in your history" refusal.
- **v2.0.9** — toggle tooltips unclipped; the Spotify warning can be retracted by a healthy download.
- **v2.0.8** — the false "Spotify unavailable" banner fixed for good; notifications fit on screen; hover sheen only on hover.
- **v2.0.7** — history records where files went (size + folder button); real SVG icons replace ~80 emoji; What's New is data.
- **v2.0.6** — the app opens even when the helper is quarantined; nothing self-modifies at runtime; FFmpeg ships once; faster fragmented downloads.
- **Earlier** — see the [full release history](https://github.com/Makerxm800/IDLR-App/releases).

</details>

---

**Your data stays local.** Accounts, history and settings live in `~/.idlr_app/` on your machine (or `IDLR-Data` beside the exe in the portable build). Network traffic is the download request to the source site and update checks — nothing else phones home. Fonts (IDLR Sans and IDLR Mono, customized from Space Grotesk and Space Mono under the SIL Open Font License — see `assets/fonts/LICENSE.txt`) are bundled with the app.

**License:** MIT

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

- Committers and reviewers: [Makerxm800](https://github.com/Makerxm800)
- Approvers: [Makerxm800](https://github.com/Makerxm800)

**Privacy policy:** IDLR stores accounts, history and settings locally on your machine. This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it — network traffic is the download request to the source site you chose and update checks against this repository's releases.
