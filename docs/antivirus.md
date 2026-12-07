# Security software flags IDLR

A detection should be taken seriously, but one heuristic detection by itself
does not prove that a file is infected. Source code review also cannot prove
that a released executable was built from that source.

If Windows Security or another scanner flags an IDLR file:

1. Do not run it, restore it from quarantine, disable protection, or add an
   antivirus exclusion. Leave the file quarantined or remove it.
2. Confirm that you downloaded from the official
   [IDLR-App GitHub releases](https://github.com/Makerxm800/IDLR-App/releases).
   A matching SHA-256 hash can confirm that a file matches a published copy,
   but does not independently prove that the published copy is safe.
3. Send the detection name, file hash, and official release link to the
   security vendor through its false-positive reporting process. You can also
   report it to the project maintainer. Do not publicly upload files that may
   contain personal or confidential data.
4. Wait for the vendor or maintainer to review it before using that build.

The project cannot promise that every scanner will classify every build as
safe. Windows installer Authenticode signing requires a separate code-signing
certificate; signing can help establish publisher identity, but is not a
guarantee against detections.
