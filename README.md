# iPhone App Organizer (Antigravity Skill)

Automatically organize your iPhone Home Screen apps into **your existing folders** and **meaningfully named new folders** from your Mac over USB — **no jailbreak, MDM, or device supervision required**.

## Why macOS + USB?

iOS sandboxes the Home Screen (SpringBoard) from all apps and Shortcuts, so on-device iOS Shortcuts cannot list installed apps, create Home Screen folders, or move icons. Instead, this skill uses Apple's official `cfgutil` command-line tool bundled inside **Apple Configurator** (free from the Mac App Store) to safely read, reorganize, verify, and restore your Home Screen layout.

## What It Does

1. **Automatic Backups** — Saves timestamped snapshots of your Home Screen layout and installed app list before making any changes (plus a fresh pre-apply safety backup every time you apply).
2. **Respects Your Existing Folders** — Inspects the actual apps inside every existing folder to match your conventions (e.g., `Account` vs. `Finance`, `AI tools`, `Home/Appliance`, etc.) and keeps all existing folders on their current pages.
3. **Creates Meaningful New Folders** — Groups remaining unfoldered apps into clean, logical new folders (e.g., `Productivity`, `Browsers & Search`, `Sports & Fitness`, `Passwords & Security`, `Travel eSIM`).
4. **Dry-Run Preview First** — Generates a full markdown diff and enforces strict zero-loss / zero-duplicate / pagination validation before touching your iPhone.
5. **Post-Apply Verification & Instant Restore** — Reads back your live layout after applying, flags any App Library apps surfaced by iOS, and gives you a one-command undo.

## Prerequisites

- **macOS** with **Apple Configurator** installed from the Mac App Store (free).
  - `cfgutil` is already bundled inside `/Applications/Apple Configurator.app/Contents/MacOS/cfgutil` — no separate CLI install required.
- **Quit Apple Configurator (`⌘Q`)** before running (the GUI locks USB access).
- **iPhone connected over USB**, unlocked, and paired (**Trust This Computer**).
- **`uv`** (or Python 3.10+ — `organizer.py` uses only the Python standard library).
- **Optional (for `--use-gemini`):** `GEMINI_API_KEY` in your environment. Model selection uses `--model` → `GEMINI_MODEL` env var → `gemini-4-neon` by default.

## Directory Structure

```text
~/.gemini/config/skills/iphone-app-organizer/
├── SKILL.md                     # Agent skill instructions & workflow
├── README.md                    # This documentation
├── scripts/
│   └── organizer.py             # Stdlib-only CLI (snapshot, inspect, plan, apply, restore)
└── resources/
    └── default_rules.json       # Default fallback categorization rules
```

## Usage with Antigravity

Because this skill is installed globally in `~/.gemini/config/skills/iphone-app-organizer/`, you can trigger it in any Antigravity chat with prompts like:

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

# 2. Export a compact summary of existing folders & loose apps
uv run "$CLI" inspect --workdir "$WORKDIR"

# 3. Generate dry-run preview using Gemini Neon (uses GEMINI_API_KEY & GEMINI_MODEL, or --model)
uv run "$CLI" plan --workdir "$WORKDIR" --use-gemini --model gemini-4-neon

#    (Tip: add --reclassify to have Gemini Neon categorize all loose apps fresh)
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

- **Dock & Page 1 protection:** By default, the Dock (`page 0`), Page 1 loose apps (`page 1`), existing folder page positions, and web clips (like `/`) are left untouched. Pass `--include-page1` to include Page 1 loose apps.
- **Widgets & iOS 18+ blank spaces:** `cfgutil set-icon-layout` operates on the icon/folder grid and may shift or reset Home Screen widgets. Keep your backup file handy in case you want to revert.
- **App Library surfacing:** When `cfgutil set-icon-layout` applies a layout, iOS surfaces installed apps that were previously hidden only in the App Library. The `apply` command automatically reports these in `last_apply_verification.json` so you can fold them in a quick follow-up pass.
