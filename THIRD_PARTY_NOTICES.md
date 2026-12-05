# Third-party notices

Project-owned code is licensed under the MIT License in LICENSE. The following components retain their original licenses.

- `vendor/exair153x_wdt.lua`: OpenLuat/LuatOS, fixed commit `908247a62c9224c098afb54051ba6b7df4064ff0`; MIT, see `vendor/LuatOS-LICENSE` and the source header.
- LuatOS firmware: external official binaries; not included. No separate redistribution permission has been established. URLs and SHA-256 checksums are recorded in `docs/sources.json`.
- luatos-cli: external tool, not included; MIT license retained in `vendor/cli-LICENSE`. Provenance is recorded in `docs/sources.json`.
- Python runtime dependencies: pyserial (BSD) and certifi (MPL-2.0); distributed by their upstream projects. Development-only Lua tests use lupa (MIT-style). This source repository does not vendor their installed packages.
- Apple frameworks and tools are supplied by macOS/Xcode and are not included.

Any future binary installer must also ship the applicable notices for its bundled runtime and dependencies.

Desktop beta distribution additionally bundles CPython and its applicable license text, PyInstaller's bootloader (GPL with its distribution exception, included in the app's Licenses folder), pyserial/certifi with their notices, and the verified MIT luatos-cli executable. The Python distribution includes OpenSSL 3.x (Apache-2.0, `vendor/OpenSSL-LICENSE`); applicable runtime notices are copied into `Contents/Resources/Licenses`. Official LuatOS firmware is downloaded and SHA-256 checked on the user's own machine, not redistributed in the app.
