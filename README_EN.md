# RF4 Fish Radar (rf4next)

[简体中文](README.md) | **English** | [Русский](README_RU.md)

A desktop overlay fish radar and assistant tool for **Russian Fishing 4**. Built with **Python 3.12 + PySide6**; it can be run from source or packaged into a single-file exe that needs no Python installation.

> ⚠️ **Disclaimer**: This is a third-party fan-made tool with no affiliation to the official developers/publishers of *Russian Fishing 4*. It is provided for technical study and community exchange only. Tools that read game memory or simulate input may violate the game's Terms of Service and result in penalties such as account bans. **You use it entirely at your own risk.** Do not sell it or use it commercially.

## Features

- **Floating fish card**: shows in real time the fish species being fought, its tier (undersized / kept / rare ★ / super-rare ◆), weight, remaining stamina, etc. Supports switching between horizontal and vertical layouts, always-on-top without stealing focus from the game, left-click dragging, mouse-wheel zooming, and remembers the window position relative to the screen automatically.
- **Global hotkeys (work while the game is focused)**:
  - `F5`: toggle point-lock (automatic drag adjustment). Refuses to enable and shows a hint when you are not holding a rod with a reel (empty hands, landing net, or a reel-less pole). **After a fish is landed into the keepnet, it automatically restores the drag to the level it had before enabling and turns point-lock off**; press `F5` again next time you need it.
  - `F9`: toggle the "held rod tension diagnostics" window, which read-only displays the load on each component, the weakest link, the full-drag friction equivalent (`ff`) and the maximum lockable drag level computed from the load.
- **Point-lock (two-level hysteresis auto drag)**: normally stays on the high gear to tire the fish; when tension reaches the configured unlock threshold it downshifts to bleed line, and shifts back up once tension falls below the safe line; under overpressure it keeps loosening to protect the tackle; fast to release and steady to tighten, compatible with manual drag adjustments by the player.
- **Keepnet auto-key**: when the "fish kept" popup appears, automatically presses Space / Backspace according to the selected keep policy (configurable in the right-click menu, main switch off by default).
- **System tray**: an icon appears in the system tray after launch; left-click shows/hides the main window, right-click opens the full feature menu identical to the main window's.

## Quick Start

### Option 1: Run the exe (recommended for regular players)
1. Download `RF4FishRadar-v1.0.0.exe` from the GitHub **[Releases page](https://github.com/wxl2954782148/rf4-fish-radar/releases/latest)** (you can right-click "Save as" or rename it to `RF4FishRadar.exe`).
2. Start the game, enter a fishing scene, then double-click the exe (no Python required).
3. Right-click the fish card (or the tray icon) to configure features; press `F9` in game to view tension diagnostics, and `F5` when a fish bites to enable point-lock.
4. Personal settings, logs and custom fish species are stored in `%APPDATA%\RF4FishRadar\`; the exe directory stays clean, so the single file can be copied and shared directly.

### Option 2: Run from source (recommended for developers)
Requirements: Windows 10/11, Python 3.12.

```bash
pip install PySide6
# Live mode (connect to the running game)
python run_fish_radar.py
# Equivalent: python -m rf4next.app --live

# Demo mode (no game needed, preview the UI with fake data)
python -m rf4next.app --demo
```

## Build a Single-File exe

```bash
pip install pyinstaller
pyinstaller --clean --noconfirm rf4next.spec
```

The build output is `dist/RF4鱼显雷达.exe`. The packaging config only bundles the required built-in JSON, the `app.ico` icon and the injection library DLL, and excludes tests and preview files. If the desktop icon cache does not refresh, restart Explorer or run `ie4uinit.exe -show`.

## Configuration & Version Adaptation

- **Version adaptation**: memory layout offsets are defined in `rf4next/data/game_layout.json` and in the top-level constants of modules such as `rf4next/lockio.py` and `rf4next/gear.py`. The built-in layout targets game version **4.0.25755**; when a major game update changes class name hashes or field offsets, the corresponding offsets need to be updated.
- **Data files**:
  - `rf4next/data/fish_weights.json`: built-in reference weight table for fish species;
  - `rf4next/data/gear_catalog.json`: built-in gear catalog parameters (used for tension load diagnostics);
  - `data/species_user.json`: initial custom species table (copied to the writable config directory on first run; later edits are saved only in the user's own config directory).
- **Config persistence**: in source mode it reads/writes `rf4next/data/settings.json` inside the project directory; when packaged as an exe it reads/writes `%APPDATA%\RF4FishRadar\settings.json`.

## Repository Layout

```text
rf4next/
  app.py          # PySide6 window, context menu, tray, hotkeys and main-loop wiring
  paths.py        # unified path resolution for source mode / PyInstaller single-file exe
  config.py       # settings.json read/write (whitelist key merge, defaults never lost)
  hotkeys.py      # Win32 RegisterHotKey global hotkey thread (F5 / F9)
  probe.py        # memory probe: bite detection, species, state, card data
  fight.py        # fight values (stamina etc.) reading and decoding
  gear.py         # held tackle component load reading, full-drag friction equivalent ff and allowed gear calculation
  lockio.py       # point-lock sampling: current displayed gear, target drag force, effective denominator, real-time tension
  diansuo.py      # point-lock two-level hysteresis state machine and fast batch reset engine
  inject.py       # wrapper for background input injection via op_c_api_x64.dll
  keepauto.py     # keepnet auto-key and keep policy
  species.py      # species table merge, tier and keep-policy evaluation
  mem.py / layout.py / target.py  # process memory reading and IL2CPP field offset validation
run_fish_radar.py # packaging/script entry point (default --live)
rf4next.spec      # PyInstaller build config
tests/            # pure-function and state-machine unit tests (run without launching the game)
```

## Running Unit Tests

The tests do not need the game to be running:

```bash
python tests/test_pure.py
python tests/test_keepauto.py
python tests/test_diansuo.py
```

## Third-Party Components & License

- The project's own code is licensed under the **MIT License** (see `LICENSE`).
- `native/op_c_api_x64.dll` comes from DeepFire's `op_c_api` input injection library and follows its original **MIT License**; the full license text is in `native/OP-MIT-LICENSE.txt`.
- The icon artwork is a fan-made derivative avatar in the style of DeepSeek's whale girl character, used solely as the software logo.
