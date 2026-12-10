---
name: iphone-app-organizer
description: >-
  Organize iPhone Home Screen apps into existing folders and meaningfully named
  new folders from macOS over USB using Apple Configurator's cfgutil — with
  automatic backups, AI categorization, dry-run previews, zero-loss validation,
  post-apply verification, and instant restore. Use when the user asks to
  organize, clean up, sort, or categorize iPhone/iOS apps into Home Screen
  folders, back up or restore an iPhone icon layout, or fold newly installed
  iOS apps into folders.
---

# iPhone App Organizer

## Overview

Programmatically organizes an iPhone's Home Screen apps from macOS over USB
without jailbreaking, MDM, or device supervision. Uses Apple Configurator's
bundled `cfgutil` binary (`get-icon-layout`, `get installedApps`,
`set-icon-layout`) paired with AI-assisted categorization and strict safety
checks so no app is ever dropped or duplicated.

> **Platform reality:** On-device iOS Shortcuts cannot list installed apps,
> create Home Screen folders, or move icons. Always explain this briefly if the
> user asks for an on-iPhone Shortcut, and offer this macOS + USB workflow.

## Prerequisites

1. **macOS** with **Apple Configurator** installed (free from the Mac App Store).
   - `cfgutil` is bundled directly at
     `/Applications/Apple Configurator.app/Contents/MacOS/cfgutil` — users do
     **not** need to run "Install Automation Tools…".
2. **Quit Apple Configurator GUI (`⌘Q`)** before running `cfgutil` (the open GUI
   locks USB access).
3. **iPhone connected over USB, unlocked, and trusted** (`cfgutil get isPaired`
   must return `yes`).

## Workflow

Use `uv run` (or `/opt/homebrew/bin/uv run` / `python3` if Homebrew isn't on
`PATH`) with [scripts/organizer.py](./scripts/organizer.py). Keep working
files in `--workdir` (defaults to `~/.local/share/iphone-app-organizer`, or use
the active workspace if appropriate).

### 1. Snapshot & Back Up Current Layout

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py snapshot \
  --workdir ~/.local/share/iphone-app-organizer
```

- Verifies Apple Configurator GUI is closed and the iPhone is paired.
- Saves timestamped backups in `<workdir>/backups/layout_<ts>.json` and
  `installed_apps_<ts>.json`.
- If `isPaired` is `no` or `no devices found`, ask the user to plug in and
  unlock their iPhone, tap **Trust**, and quit Apple Configurator (`⌘Q`).

### 2. Inspect Existing Folders & Loose Apps

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py inspect \
  --workdir ~/.local/share/iphone-app-organizer
```

Read `<workdir>/inspection_summary.json` (which automatically batch-fetches and
caches official iOS App Store metadata in `<workdir>/appstore_cache.json`) to see:

- **Dock** apps (always left untouched)
- **Existing folders** with their page number, `top_genres`, and sample apps
  (infer each folder's exact user convention from its actual apps, not just its
  title)
- **Loose apps by page** with `bundleIdentifier`, `displayName`, `itunesName`,
  `appStoreName`, `primaryGenre`, `genres`, and a concise App Store `description`

### 3. Categorize Loose Apps (App Store Metadata + AI Classification)

Optionally create or update `<workdir>/categorization_rules.json` (or let `plan`
infer folder names directly from the App Store metadata using built-in defaults
`{"keep_untouched_pages": [0, 1], "keep_untouched_items": ["/"], "assignments": {}, "keyword_fallbacks": []}`):

- **Preserve user habits by default:** Keep Dock (`page 0`), Page 1 core Apple
  apps (`page 1`, unless the user asks to fold Page 1), the relative ordering
  of existing folders, and special web clips (such as `"/"` or URLs).
- **Dense Home Screen packing (no unfilled real estate before the last page):**
  Every Home Screen page before the final page must be packed to `24/24` items;
  **only the last Home Screen page** may have fewer than 24 items. Existing
  folders shift forward in order to fill any open slots created when loose apps
  are folded.
- **Prefer existing folders first:** Match every loose app to an existing folder
  whose current apps share the same theme. Respect exact folder spelling and
  casing (e.g., `AI tools`, `Real Estates`, `中国银行`).
- **Infer meaningful new folders from App Store names & descriptions:** Instead
  of relying on hardcoded `new_folders`, group remaining unfoldered apps by what
  their iOS App Store title, genres, and description actually say (avoid
  single-app folders; group 2+ related apps under concise 1–3 word names).

### 4. Generate Dry-Run Preview (Mandatory Before Applying)

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py plan \
  --workdir ~/.local/share/iphone-app-organizer \
  --rules ~/.local/share/iphone-app-organizer/categorization_rules.json
```

To classify unmapped apps (or all loose apps with `--reclassify`) directly via
the Gemini API using `GEMINI_API_KEY` and `GEMINI_MODEL` (or override with
`--model gemini-4-neon`):

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py plan \
  --workdir ~/.local/share/iphone-app-organizer \
  --use-gemini --model gemini-4-neon --reclassify
```

- Model precedence: `--model` flag → `GEMINI_MODEL` environment variable →
  `gemini-4-neon`.
- Writes `<workdir>/proposed_layout.json` and `<workdir>/dry_run_report.md`.
- Enforces strict invariants:
  - Exact item conservation (`Counter` equality — 0 dropped, 0 duplicated).
  - Home Screen pages ≤ 24 items, with **every page before the last page packed
    to 24/24 items** (only the final Home Screen page may have unfilled real
    estate).
  - Multi-page folder encoding: flat array if ≤ 9 apps; nested sub-arrays of
    ≤ 9 apps if > 9 apps (never mixed).
- Present the dry-run preview to the user (as a markdown artifact if large) and
  **wait for explicit approval** before applying.
- Mention the **widgets caveat**: `cfgutil set-icon-layout` rearranges the icon
  grid and may shift or clear Home Screen widgets or iOS 18+ blank spaces.

### 5. Apply Layout & Verify Live State

Only after user approval:

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py apply \
  --workdir ~/.local/share/iphone-app-organizer \
  --yes
```

- Automatically takes a fresh `pre_apply_layout_<ts>.json` backup right before
  writing.
- Re-validates parity against the live device layout (fails loudly if apps were
  installed/removed since planning).
- Reads back the live layout after applying and writes
  `<workdir>/last_apply_verification.json`.
- **Check `surfaced_app_library_items`:** When `cfgutil set-icon-layout` runs,
  iOS automatically surfaces installed apps that were previously hidden only in
  the App Library onto Home Screen pages. Report any surfaced apps to the user
  and offer a quick second pass to fold them into existing folders.

### 6. Undo / Restore Anytime

```bash
uv run ~/.gemini/config/skills/iphone-app-organizer/scripts/organizer.py restore \
  --backup <path-to-backup-layout.json>
```

## Utility Scripts

All commands live in [scripts/organizer.py](./scripts/organizer.py) (stdlib-only,
no pip install required):

| Subcommand | Purpose | Key Options |
| :--- | :--- | :--- |
| `snapshot` | Back up live layout & installed apps | `--workdir` |
| `inspect` | Export compact folders + loose apps JSON (with App Store metadata) | `--workdir`, `--output`, `--country`, `--no-appstore`, `--refresh-appstore` |
| `plan` | Generate `proposed_layout.json` & `dry_run_report.md` | `--workdir`, `--live`, `--rules`, `--include-page1`, `--use-gemini`, `--model`, `--reclassify`, `--country`, `--no-appstore`, `--refresh-appstore` |
| `apply` | Pre-backup, validate, push layout, & verify live | `--workdir`, `--layout`, `--yes`, `--force` |
| `restore` | Restore any backup JSON to connected iPhone | `--backup` |

## Common Mistakes

1. **Leaving Apple Configurator GUI open:** `cfgutil` can hang or fail while the
   GUI app holds the USB session. Always have the user quit Apple Configurator
   (`⌘Q`) first.
2. **Mixing flat and nested items in folders > 9 apps:** In `cfgutil` layout
   JSON, a folder with > 9 apps MUST use nested sub-arrays of at most 9 items
   (`["Name", [9 apps], [remaining apps]]`). `organizer.py` handles this
   automatically — never hand-edit flat lists past 9 items.
3. **Ignoring surfaced App Library apps:** After `set-icon-layout`, always check
   `last_apply_verification.json` for `surfaced_app_library_items` so no loose
   apps go unnoticed.
4. **Leaving unfilled slots on intermediate Home Screen pages:** Every Home
   Screen page before the final page must have `24` items; only the last page
   may have `< 24` items. Never hand-edit `proposed_layout.json` in a way that
   leaves gaps on earlier pages (`organizer.py` compacts pages automatically and
   rejects underfilled non-final pages during validation).
5. **Skipping dry-run approval:** Never run `apply` without first showing the
   user the proposed moves and confirming their backup path.
