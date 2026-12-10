# iPhone App Organizer (Antigravity Skill)

Automatically organize your iPhone Home Screen apps into **your existing folders** and **meaningfully named new folders** from your Mac over USB — **no jailbreak, MDM, or device supervision required**.

## Why macOS + USB?

iOS sandboxes the Home Screen (SpringBoard) from all apps and Shortcuts, so on-device iOS Shortcuts cannot list installed apps, create Home Screen folders, or move icons. Instead, this skill uses Apple's official `cfgutil` command-line tool bundled inside **Apple Configurator** (free from the Mac App Store) to safely read, reorganize, verify, and restore your Home Screen layout.

## What It Does

1. **Automatic Backups** — Saves timestamped snapshots of your Home Screen layout and installed app list before making any changes (plus a fresh pre-apply safety backup every time you apply).
2. **Respects Your Existing Folders & Compacts Pages** — Inspects the actual apps inside every existing folder to match your conventions (e.g., `Account` vs. `Finance`, `AI tools`, `Home/Appliance`, etc.), preserves existing folder ordering, and packs every Home Screen page to 24 slots so **only the last page can have unfilled real estate**.
3. **Infers Meaningful New Folders from the iOS App Store** — Automatically enriches apps with their official iOS App Store title, genres, and description (via Apple's public Lookup API, cached locally) to dynamically infer concise new folder names — no hardcoded folder lists required.
4. **Dry-Run Preview First** — Generates a full markdown diff and enforces strict zero-loss / zero-duplicate / pagination validation before touching your iPhone.
5. **Post-Apply Verification & Instant Restore** — Reads back your live layout after applying, flags any App Library apps surfaced by iOS, and gives you a one-command undo.

## Prerequisites

### 1. Hardware & Operating System

- **Mac running macOS** — `Apple Configurator` and `cfgutil` are macOS-only (the CLI also uses macOS `pgrep` to ensure the GUI is closed).
- **iPhone running iOS** — no jailbreak, MDM, or device supervision required.
- **USB data cable** (USB-C or Lightning) — charge-only cables and Wi-Fi sync are not supported by `cfgutil`.
- **Single connected iOS device** — connect only one iPhone/iPad over USB at a time (the CLI targets the connected device automatically without an ECID filter).

### 2. Apple Configurator (`cfgutil`)

- Install **Apple Configurator** (free) from the **Mac App Store** into `/Applications/Apple Configurator.app`.
- **Open Apple Configurator once** after installation to accept the license agreement (and approve any macOS USB prompts), then **quit it completely (`⌘Q`)** before running the tool. The open GUI locks USB access, and `organizer.py` will refuse to run while it is open.
- `cfgutil` is automatically detected from your `PATH`, `/Applications/Apple Configurator.app/Contents/MacOS/cfgutil`, or `/usr/local/bin/cfgutil` — running *Install Automation Tools…* is **not** required unless you want `cfgutil` on your `PATH`.

### 3. iPhone Connection & Pairing

- Connect your iPhone over USB, **unlock it**, and tap **Trust This Computer** (entering your passcode) when prompted.
- If macOS prompts *"Allow accessory to connect?"*, click **Allow**.
- Keep your iPhone **unlocked** while running `snapshot`, `apply`, and `restore`.

### 4. Python Runtime (`uv` or Python 3.10+)

- **`uv`** (recommended, e.g., `brew install uv`) **or** **Python 3.10+** (`python3` can be used anywhere `uv run` is shown below).
- **Zero third-party dependencies** — `scripts/organizer.py` uses only the Python standard library (no `pip install` or virtual environment required).
- A writable working directory for backups and plans — defaults to `~/.local/share/iphone-app-organizer` (created automatically; override with `--workdir`).

### 5. Optional: Antigravity (for Agent Skill Usage)

- To use this repo as a conversational Antigravity skill, clone it into `~/.gemini/config/skills/iphone-app-organizer/` (see **Installation** below).
- You can also run `scripts/organizer.py` directly as a standalone CLI from any directory without Antigravity.

### 6. Network Access (Optional — for App Store Lookup & `--use-gemini`)

- **iOS App Store Metadata Lookup (automatic, no API key needed):** `inspect` and `plan` query `https://itunes.apple.com/lookup` in batches (with multi-region fallback and local caching in `<workdir>/appstore_cache.json`) to fetch each app's official App Store title, genres, and description for folder inference. Pass `--no-appstore` to run 100% offline.
- **Optional Gemini API (`--use-gemini`):** Only needed if running `organizer.py plan --use-gemini` directly from the CLI. (When used via Antigravity chat, the agent can categorize apps directly from `inspection_summary.json`; omitting `--use-gemini` infers folders deterministically from App Store descriptions & genres.)
  - **API Key:** Set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) in your environment from [Google AI Studio](https://aistudio.google.com/apikey).
  - **Model Selection:** `--model <id>` flag → `GEMINI_MODEL` env var → `gemini-4-neon` (default; an optional `models/` prefix is stripped automatically).
  - **Endpoint:** Outbound HTTPS access to `generativelanguage.googleapis.com`.

### Pre-Flight Verification

Run these two checks before your first snapshot to confirm everything is ready:

```bash
# 1. Confirm Apple Configurator GUI is closed and your iPhone is paired
"/Applications/Apple Configurator.app/Contents/MacOS/cfgutil" get isPaired
# Expected output: yes

# 2. Confirm uv (or Python 3.10+) is installed
uv --version || python3 --version
```

## Installation

Clone this repository into your global Antigravity skills directory (or anywhere else for standalone CLI use):

```bash
git clone https://github.com/ah6511/iphone-app-organizer.git \
  ~/.gemini/config/skills/iphone-app-organizer
```

## Directory Structure

```text
~/.gemini/config/skills/iphone-app-organizer/
├── SKILL.md                     # Agent skill instructions & workflow
├── README.md                    # This documentation
├── scripts/
│   └── organizer.py             # Stdlib-only CLI (snapshot, inspect, plan, apply, restore)
└── resources/
    └── default_rules.json       # Default config (protected pages/items & optional overrides)
```

## Usage with Antigravity

Once cloned into `~/.gemini/config/skills/iphone-app-organizer/`, you can trigger this skill in any Antigravity chat with prompts like:

- *"Organize the loose apps on my iPhone into my existing folders and create new folders where needed — show me a dry-run preview first."*
- *"Back up my iPhone Home Screen layout."*
- *"Fold the newly downloaded apps on my iPhone into folders."*
- *"Restore my previous iPhone Home Screen layout from backup."*

## Direct CLI Usage

```bash
CLI="$HOME/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py"
WORKDIR="$HOME/.local/share/iphone-app-organizer"

# 1. Back up current layout & installed apps from your connected iPhone
uv run "$CLI" snapshot --workdir "$WORKDIR"

# 2. Export a compact summary of existing folders & loose apps (enriched with iOS App Store descriptions)
uv run "$CLI" inspect --workdir "$WORKDIR"

# 3a. Generate dry-run preview inferring folders from App Store names, genres & descriptions
uv run "$CLI" plan --workdir "$WORKDIR"

# 3b. Or infer folders with Gemini using the enriched App Store descriptions
uv run "$CLI" plan --workdir "$WORKDIR" --use-gemini --model gemini-4-neon --reclassify

# 4. Apply approved layout (takes a fresh pre-apply backup & verifies live state)
uv run "$CLI" apply --workdir "$WORKDIR"

# 5. Undo / restore any saved backup anytime
uv run "$CLI" restore --backup "$WORKDIR/backups/pre_apply_layout_<timestamp>.json"
```

### Optional: Auto-Run Dry-Run When Plugging In Your iPhone

```bash
"/Applications/Apple Configurator.app/Contents/MacOS/cfgutil" exec \
  -a "uv run $HOME/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py plan --live --workdir $HOME/.local/share/iphone-app-organizer"
```

## Safety Notes & Known iOS Quirks

- **Dock, Page 1 & dense page packing:** By default, the Dock (`page 0`), Page 1 loose apps (`page 1`), and web clips (like `/`) are left untouched (pass `--include-page1` to also fold Page 1 loose apps). Existing folders keep their relative order and automatically compact forward so every Home Screen page before the last is completely filled (`24/24` slots) and only the final page has unfilled real estate.
- **Widgets & iOS 18+ blank spaces:** `cfgutil set-icon-layout` operates on the icon/folder grid and may shift or reset Home Screen widgets. Keep your backup file handy in case you want to revert.
- **App Library surfacing:** When `cfgutil set-icon-layout` applies a layout, iOS surfaces installed apps that were previously hidden only in the App Library. The `apply` command automatically reports these in `last_apply_verification.json` so you can fold them in a quick follow-up pass.
