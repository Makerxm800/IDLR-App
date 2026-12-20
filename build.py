"""Build IDLR desktop binaries for the current operating system.

The media helpers are bundled with the app, and shared FFmpeg files are staged
once beside them to avoid duplicating large binaries. Windows builds include
version metadata; Authenticode signing is optional and requires a configured
certificate. Neither packaging nor signing guarantees that security products
will accept a build, so flagged files must not be whitelisted.
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent

# Never imported by a headless yt-dlp/spotdl worker; see run_pyinstaller().
BUNDLE_EXCLUDES = (
    "tkinter",
    "matplotlib",
    "IPython",
    "pytest",
    "notebook",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
)
DIST = ROOT / "dist"
BUILD = ROOT / "build"
IS_WINDOWS = sys.platform == "win32"
WORKERS = (("idlr-worker", "download_worker.py"), ("IDLR-spotdl", "spotdl_worker.py"))


def _version_fields():
    """Version tuple for the Windows version resource (major,minor,patch,build).

    Read from `package.json`, which `scripts/set_version.py` keeps in step with
    the Tauri config, the Rust constants and the git tag. There is deliberately
    no fallback constant here: stamping the exe with whatever version was hard-
    coded at release time is how a build advertises the update it already
    installed, so a missing manifest is a build error instead.
    """
    manifest = ROOT / "package.json"
    try:
        raw = str(json.loads(manifest.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(
            f"build.py: cannot read the version from {manifest} ({exc!r}). "
            "Run `python scripts/set_version.py X.Y.Z` before packaging."
        )
    parts = []
    for chunk in str(raw).split(".")[:4]:
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4]), ".".join(str(part) for part in parts[:3])


def write_windows_version_file(path, name, version_text):
    """Emit a PyInstaller version-info file so the exe carries real metadata.

    The names below are PyInstaller's `FixedFileInfo` keyword arguments (the
    file is `eval()`'d against PyInstaller's own versioninfo classes), so an
    unknown kwarg is a hard build error — `tests/test_build.py` locks this.
    """
    version_tuple, _ = _version_fields()
    description = f"IDLR App — {name} (local media downloader helper)"
    content = (
        "# UTF-8\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(\n"
        f"    filevers={version_tuple},\n"
        f"    prodvers={version_tuple},\n"
        "    mask=0x3f,\n"
        "    flags=0x0,\n"
        "    OS=0x40004,\n"
        "    fileType=0x1,\n"
        "    subtype=0x0,\n"
        "    date=(0, 0)\n"
        "  ),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable('040904B0', [\n"
        "        StringStruct('CompanyName', 'IDLR'),\n"
        f"        StringStruct('FileDescription', '{description}'),\n"
        f"        StringStruct('FileVersion', '{version_text}'),\n"
        f"        StringStruct('InternalName', '{name}'),\n"
        "        StringStruct('LegalCopyright', 'MIT License'),\n"
        f"        StringStruct('OriginalFilename', '{name}.exe'),\n"
        "        StringStruct('ProductName', 'IDLR App'),\n"
        f"        StringStruct('ProductVersion', '{version_text}')\n"
        "      ])\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n"
        "  ]\n"
        ")\n"
    )
    Path(path).write_text(content, encoding="utf-8")
    return path


def sign_windows(paths):
    """Authenticode-sign built binaries when a certificate is configured.

    Set IDLR_SIGN_THUMBPRINT (and optionally IDLR_SIGN_TIMESTAMP_URL) to use the
    Windows signtool that ships with the SDK. Unsigned builds still work.
    """
    thumbprint = os.environ.get("IDLR_SIGN_THUMBPRINT", "").strip()
    if not IS_WINDOWS or not thumbprint:
        return False
    tool = shutil.which("signtool.exe") or shutil.which("signtool")
    if tool is None:
        print("IDLR: IDLR_SIGN_THUMBPRINT is set but signtool.exe was not found; skipping signing.")
        return False
    timestamp = os.environ.get("IDLR_SIGN_TIMESTAMP_URL", "http://timestamp.digicert.com")
    for target in paths:
        if not Path(target).is_file():
            continue
        subprocess.run(
            [tool, "sign", "/fd", "SHA256", "/tr", timestamp, "/td", "SHA256",
             "/sha1", thumbprint, str(target)],
            check=True,
        )
        print(f"IDLR: signed {Path(target).name}")
    return True


def fetch_ffmpeg_for_bundling():
    """Make static-ffmpeg download FFmpeg before packaging.

    Otherwise the installed app would need to fetch FFmpeg on first use, which
    can fail on a restricted network or in a read-only install location.
    """
    try:
        import static_ffmpeg
    except Exception as exc:  # not installed: the app still works, just warns
        print(f"IDLR: static-ffmpeg unavailable ({exc}); FFmpeg will not be bundled.")
        return False
    try:
        static_ffmpeg.add_paths()
        found = shutil.which("ffmpeg")
        print(f"IDLR: FFmpeg ready for bundling: {found}" if found
              else "IDLR: FFmpeg could not be resolved; continuing without it.")
        return bool(found)
    except Exception as exc:
        print(f"IDLR: could not prepare FFmpeg for bundling ({exc}). "
              "The app will use a system FFmpeg, or explain that it needs one.")
        return False


def ffmpeg_staging_dir():
    return DIST / "ffmpeg"


def stage_ffmpeg_for_bundling():
    """Copy the FFmpeg binaries into `dist/ffmpeg/` so they ship *once*.

    Staging FFmpeg once avoids embedding a separate copy in each helper and
    keeps the installer smaller. The files are installed beside the helpers
    and can be found by app.py without a runtime download.

    tauri.conf.json maps `../dist/ffmpeg/*` to `binaries/ffmpeg/`, so the files
    land next to the helpers in the install folder, are written once by the
    installer, and app.py finds them by looking beside its own executable.
    """
    target = ffmpeg_staging_dir()
    target.mkdir(parents=True, exist_ok=True)
    staged = []
    for tool in ("ffmpeg", "ffprobe"):
        source = shutil.which(tool)
        if not source:
            continue
        destination = target / (tool + (".exe" if IS_WINDOWS else ""))
        shutil.copy2(source, destination)
        staged.append(f"{tool}: {destination.stat().st_size / 1048576:.1f} MB")
    if len(staged) < 2:
        # Tauri refuses a resource glob that matches no file, and an IDLR build
        # without FFmpeg is still a working app — it says so in the UI instead
        # of crashing. A placeholder keeps the bundle building either way.
        (target / "FFmpeg-not-staged.txt").write_text(
            "IDLR expects ffmpeg and ffprobe next to this file. This build could "
            "not stage them (no FFmpeg was available at build time), so IDLR will "
            "fall back to a system FFmpeg and say so in the banner instead of "
            "failing.\n",
            encoding="utf-8",
        )
    print("IDLR: staged shared FFmpeg for bundling — " + (", ".join(staged) if staged
          else "nothing found; the app will use a system FFmpeg"))
    return len(staged) == 2


def run_pyinstaller(name, script):
    work = BUILD / name
    work.mkdir(parents=True, exist_ok=True)
    _, version_text = _version_fields()
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        # Keep a single-file worker and avoid an additional UPX compression
        # layer; the version resource below identifies the product and version.
        "--noupx",
        "--onefile",
        "--name",
        name,
        "--distpath",
        str(DIST),
        "--workpath",
        str(work),
        "--specpath",
        str(work),
        "--collect-all",
        "yt_dlp",
        # Only the module: `--collect-all` would also embed the ~80 MB of FFmpeg
        # binaries it downloaded into its package folder, per helper. The shared
        # copy staged by stage_ffmpeg_for_bundling() is what ships now.
        "--collect-submodules",
        "static_ffmpeg",
        "--collect-all",
        "spotdl",
        "--collect-all",
        "ytmusicapi",
    ]
    # --collect-all can include optional GUI, plotting, and test dependencies
    # that a headless downloader never imports. Excluding them reduces package
    # size and startup work.
    for module in BUNDLE_EXCLUDES:
        command += ["--exclude-module", module]
    if IS_WINDOWS:
        version_file = write_windows_version_file(work / f"{name}.version.txt", name, version_text)
        command += ["--version-file", str(version_file)]
    command.append(str(ROOT / script))
    subprocess.run(command, cwd=ROOT, check=True)


def windows_short_path(path):
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(
        str(path), buffer, len(buffer)
    )
    if not length or length >= len(buffer) or " " in buffer.value:
        raise RuntimeError(f"Could not resolve a cmd-safe path for {path}.")
    return buffer.value

PORTABLE_MARKER = "IDLR-portable.txt"
PORTABLE_README = """IDLR App — portable build
=========================

No installation needed: unzip this folder anywhere and run "IDLR App.exe".

Keep the whole folder together — the binaries/ and browser-ui/ folders next
to the exe are part of the app (download helpers, FFmpeg, interface).

Your account, history and settings are stored in the IDLR-Data folder beside
the exe, so the whole thing travels with the folder. If that location is not
writable, IDLR falls back to the usual .idlr_app folder in your user profile
and says so in Settings.

Portable builds update manually: download the new portable zip from the
IDLR releases page and replace this folder (keep your IDLR-Data folder).
The in-app updater belongs to the installed build and will not overwrite a
portable copy.

If security software flags a file, keep it quarantined; do not restore it or
add an antivirus exclusion. See the safe-alert guidance in the repository.
"""


def make_windows_portable(release_dir, dist_dir, frontend_dir, out_dir):
    """Zip the built Windows app as a no-install portable folder.

    The layout mirrors what the installed app already expects beside its exe
    (Tauri's resource dir is the exe folder on Windows): the exe, binaries/
    with both helpers and the shared FFmpeg, and browser-ui/. A marker file
    tells the shell this copy is portable, so data lives beside the exe and
    updates stay manual instead of the installer updater overwriting it.
    Missing pieces are a build error, never a silently broken zip.
    """
    release_dir, dist_dir = Path(release_dir), Path(dist_dir)
    frontend_dir, out_dir = Path(frontend_dir), Path(out_dir)
    exe = next((release_dir / name for name in ("IDLR App.exe", "idlr.exe")
                if (release_dir / name).is_file()), None)
    if exe is None:
        raise FileNotFoundError(
            f"Windows portable: no IDLR exe in {release_dir} — build the Tauri app first.")
    members = [(exe, exe.name)]
    for helper in ("idlr-worker.exe", "IDLR-spotdl.exe"):
        source = dist_dir / helper
        if not source.is_file():
            raise FileNotFoundError(f"Windows portable: helper {helper} missing from {dist_dir}.")
        members.append((source, f"binaries/{helper}"))
    ffmpeg_dir = dist_dir / "ffmpeg"
    if ffmpeg_dir.is_dir():
        for tool in sorted(ffmpeg_dir.iterdir()):
            if tool.is_file():
                members.append((tool, f"binaries/ffmpeg/{tool.name}"))
    for asset in ("index.html", "favicon.svg"):
        source = frontend_dir / asset
        if not source.is_file():
            raise FileNotFoundError(f"Windows portable: {asset} missing from {frontend_dir}.")
        members.append((source, f"browser-ui/{asset}"))
    fonts = sorted((frontend_dir / "assets" / "fonts").glob("*.woff2"))
    if not fonts:
        raise FileNotFoundError(
            f"Windows portable: bundled IDLR fonts missing from {frontend_dir}.")
    for font in fonts:
        members.append((font, f"browser-ui/assets/fonts/{font.name}"))
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / "IDLR-App-Portable.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for source, arcname in members:
            bundle.write(source, f"IDLR-App-Portable/{arcname}")
        bundle.writestr(f"IDLR-App-Portable/{PORTABLE_MARKER}",
                        "This marker tells IDLR it is running as a portable build.\n")
        bundle.writestr("IDLR-App-Portable/README-PORTABLE.txt", PORTABLE_README)
    print(f"IDLR: Windows portable ready: {archive} "
          f"({archive.stat().st_size / 1048576:.1f} MB, {len(members) + 2} files)")
    return archive


def main():
    DIST.mkdir(exist_ok=True)
    fetch_ffmpeg_for_bundling()
    stage_ffmpeg_for_bundling()
    run_pyinstaller("idlr-worker", "download_worker.py")
    run_pyinstaller("IDLR-spotdl", "spotdl_worker.py")

    if not (DIST / ("idlr-worker.exe" if IS_WINDOWS else "idlr-worker")).is_file():
        raise FileNotFoundError("PyInstaller did not produce the IDLR media worker.")

    sign_windows([DIST / ("idlr-worker.exe" if IS_WINDOWS else "idlr-worker"),
                  DIST / ("IDLR-spotdl.exe" if IS_WINDOWS else "IDLR-spotdl")])

    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if npm is None:
        raise RuntimeError("Node.js and npm are required to build the Tauri desktop app.")
    if IS_WINDOWS:
        bundles = "nsis"
    elif sys.platform == "darwin":
        bundles = "app,dmg"
    else:
        bundles = "deb,appimage"
    if IS_WINDOWS:
        vs_dev_cmd = (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Microsoft Visual Studio"
            / "2022"
            / "BuildTools"
            / "Common7"
            / "Tools"
            / "VsDevCmd.bat"
        )
        if vs_dev_cmd.is_file():
            env = os.environ.copy()
            cargo_bin = Path.home() / ".cargo" / "bin"
            if cargo_bin.is_dir():
                env["PATH"] = f"{cargo_bin}{os.pathsep}{env.get('PATH', '')}"
            command = (
                f"call {windows_short_path(vs_dev_cmd)} -arch=x64 -host_arch=x64 >nul"
                f" && npm run tauri -- build --bundles {bundles}"
            )
            subprocess.run(
                [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", command],
                cwd=ROOT,
                env=env,
                check=True,
            )
        else:
            subprocess.run([npm, "run", "tauri", "--", "build", "--bundles", bundles], cwd=ROOT, check=True)
    else:
        subprocess.run([npm, "run", "tauri", "--", "build", "--bundles", bundles], cwd=ROOT, check=True)

    if IS_WINDOWS:
        sign_windows(sorted(ROOT.glob("src-tauri/target/release/bundle/nsis/*-setup.exe")))
        release_dir = ROOT / "src-tauri" / "target" / "release"
        sign_windows([release_dir / "IDLR App.exe", release_dir / "idlr.exe"])
        make_windows_portable(release_dir, DIST, ROOT / "frontend-dist",
                              release_dir / "bundle" / "portable")

    print(f"IDLR native desktop build complete: {ROOT / 'src-tauri' / 'target' / 'release'}")


if __name__ == "__main__":
    main()
