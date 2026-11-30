#!/usr/bin/env python3
"""
iPhone Home Screen Folder Organizer CLI (macOS + Apple Configurator cfgutil).

Safely snapshots, inspects, plans (dry-run), applies, verifies, and restores
iPhone Home Screen folder layouts over USB without jailbreaking or MDM.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_RULES_TEMPLATE = SKILL_DIR / "resources" / "default_rules.json"
DEFAULT_WORKDIR = Path.home() / ".local" / "share" / "iphone-app-organizer"

MAX_ITEMS_PER_PAGE = 24
MAX_APPS_PER_FOLDER_PAGE = 9

APPLE_BUILTIN_NAMES: dict[str, str] = {
    "com.apple.mobilephone": "Phone",
    "com.apple.mobilemail": "Mail",
    "com.apple.mobilesafari": "Safari",
    "com.apple.mobiletimer": "Clock",
    "com.apple.Preferences": "Settings",
    "com.apple.Maps": "Apple Maps",
    "com.apple.camera": "Camera",
    "com.apple.mobileslideshow": "Photos",
    "com.apple.mobilenotes": "Notes",
    "com.apple.MobileSMS": "Messages",
    "com.apple.calculator": "Calculator",
    "com.apple.news": "Apple News",
    "com.apple.AppStore": "App Store",
    "com.apple.MobileStore": "iTunes Store",
    "com.apple.iBooks": "Apple Books",
    "com.apple.Health": "Health",
    "com.apple.Bridge": "Watch",
    "com.apple.mobilecal": "Calendar",
    "com.apple.DocumentsApp": "Files",
    "com.apple.freeform": "Freeform",
    "com.apple.Translate": "Translate",
    "com.apple.podcasts": "Podcasts",
    "com.apple.shortcuts": "Shortcuts",
    "com.apple.Passwords": "Passwords",
    "com.apple.Fitness": "Fitness",
    "com.apple.journal": "Journal",
    "com.apple.reminders": "Reminders",
    "com.apple.Preview": "Preview",
    "com.apple.games": "Apple Games",
    "com.apple.GenerativePlaygroundApp": "Image Playground",
    "com.apple.Magnifier": "Magnifier",
    "com.apple.compass": "Compass",
    "com.apple.tips": "Tips",
    "com.apple.VoiceMemos": "Voice Memos",
    "com.apple.MobileAddressBook": "Contacts",
    "com.apple.findmy": "Find My",
    "com.apple.Passbook": "Wallet",
    "com.apple.Home": "Home",
    "com.apple.tv": "Apple TV",
    "com.apple.facetime": "FaceTime",
    "com.apple.measure": "Measure",
    "com.apple.Music": "Apple Music",
    "com.apple.stocks": "Stocks",
    "com.apple.weather": "Weather",
}


class RateLimitError(RuntimeError):
    """Raised when an external API returns HTTP 429."""


def find_cfgutil() -> str:
    """Locate Apple Configurator's cfgutil binary."""
    candidates = [
        shutil.which("cfgutil"),
        "/Applications/Apple Configurator.app/Contents/MacOS/cfgutil",
        "/usr/local/bin/cfgutil",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError(
        "Could not find `cfgutil`. Install Apple Configurator (free) from the Mac App Store."
    )


def ensure_configurator_gui_closed() -> None:
    """Fail cleanly if Apple Configurator GUI is running and could lock USB access."""
    res = subprocess.run(
        ["pgrep", "-x", "Apple Configurator"],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0 and res.stdout.strip():
        raise RuntimeError(
            "Apple Configurator GUI is open. Quit it (⌘Q) before running cfgutil."
        )


def run_cfgutil(args: list[str], expect_json: bool = False) -> str:
    """Run cfgutil and return stdout. Handles cfgutil's quirk of returning exit code 1 with valid JSON."""
    cfgutil = find_cfgutil()
    res = subprocess.run([cfgutil, *args], capture_output=True, text=True)
    if res.returncode != 0:
        if expect_json and res.stdout.strip():
            try:
                parsed = json.loads(res.stdout)
                if isinstance(parsed, list):
                    return res.stdout
                if isinstance(parsed, dict) and parsed.get("Output"):
                    errs = parsed.get("Errors") or {}
                    has_real_error = any(bool(v) for v in errs.values()) if isinstance(errs, dict) else bool(errs)
                    if not has_real_error:
                        return res.stdout
            except json.JSONDecodeError:
                pass
        err = (res.stderr or res.stdout).strip()[:1000]
        raise RuntimeError(f"cfgutil {' '.join(args)} failed:\n{err}")
    return res.stdout


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def parse_installed_apps(installed_raw: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Return mapping bundleIdentifier -> {displayName, itunesName}."""
    apps: dict[str, dict[str, str]] = {}
    output = installed_raw.get("Output", {}) if isinstance(installed_raw, dict) else {}
    for _, device_data in output.items():
        if not isinstance(device_data, dict):
            continue
        for entry in device_data.get("installedApps", []):
            if not isinstance(entry, dict):
                continue
            bid = entry.get("bundleIdentifier")
            if bid:
                apps[bid] = {
                    "displayName": entry.get("displayName") or bid,
                    "itunesName": entry.get("itunesName") or "",
                }
    return apps


def app_label(bid: str, app_map: dict[str, dict[str, str]]) -> str:
    """Human-readable label for a bundle ID."""
    info = app_map.get(bid)
    if info:
        disp = info["displayName"]
        it = info["itunesName"]
        if it and it.lower() != disp.lower():
            return f"{disp} ({it})"
        return disp
    return APPLE_BUILTIN_NAMES.get(bid, bid)


def flatten_folder(folder_arr: list[Any]) -> tuple[str, list[str]]:
    """Extract folder name and flat list of bundle IDs from a cfgutil folder node."""
    name = folder_arr[0]
    items: list[str] = []
    for elem in folder_arr[1:]:
        if isinstance(elem, list):
            items.extend(elem)
        else:
            items.append(elem)
    return name, items


def encode_folder(
    name: str,
    items: list[str],
    original_folder: list[Any] | None = None,
) -> list[Any]:
    """
    Encode a folder into cfgutil JSON format:
    - <= 9 items (and not previously nested): [name, item1, item2, ...]
    - > 9 items: [name, [page1...], [page2...], ...] with <= 9 items per sub-page.
    """
    if original_folder is not None and any(isinstance(x, list) for x in original_folder[1:]):
        orig_name, orig_items = flatten_folder(original_folder)
        if orig_name == name and items[: len(orig_items)] == orig_items:
            pages = [list(sub) for sub in original_folder[1:] if isinstance(sub, list)]
            for item in items[len(orig_items) :]:
                if not pages or len(pages[-1]) >= MAX_APPS_PER_FOLDER_PAGE:
                    pages.append([item])
                else:
                    pages[-1].append(item)
            return [name, *pages]

    if len(items) <= MAX_APPS_PER_FOLDER_PAGE:
        return [name, *items]

    pages = [
        items[i : i + MAX_APPS_PER_FOLDER_PAGE]
        for i in range(0, len(items), MAX_APPS_PER_FOLDER_PAGE)
    ]
    return [name, *pages]


def collect_all_items(layout: list[list[Any]]) -> list[str]:
    """Return every icon identifier in the layout (dock, loose, inside folders)."""
    all_items: list[str] = []
    for page in layout:
        for item in page:
            if isinstance(item, list):
                _, fitems = flatten_folder(item)
                all_items.extend(fitems)
            else:
                all_items.append(item)
    return all_items


def validate_layout(original: list[list[Any]], proposed: list[list[Any]]) -> list[str]:
    """Validate strict invariants: zero lost apps, zero duplicates, valid pagination."""
    errors: list[str] = []
    orig_counts = Counter(collect_all_items(original))
    prop_counts = Counter(collect_all_items(proposed))

    missing = orig_counts - prop_counts
    extra = prop_counts - orig_counts
    if missing:
        errors.append(f"Missing items from proposed layout: {dict(missing)}")
    if extra:
        errors.append(f"Unexpected extra items in proposed layout: {dict(extra)}")

    if len(proposed) < 2:
        errors.append("Layout must have at least 2 arrays (dock + >=1 home screen page).")

    for p_idx, page in enumerate(proposed[1:], start=1):
        if len(page) > MAX_ITEMS_PER_PAGE:
            errors.append(
                f"Home Screen Page {p_idx} has {len(page)} items (max {MAX_ITEMS_PER_PAGE})."
            )
        for item in page:
            if isinstance(item, list):
                if len(item) < 2 or not isinstance(item[0], str):
                    errors.append(f"Malformed folder on Page {p_idx}: {item!r}")
                    continue
                rest = item[1:]
                has_list = any(isinstance(x, list) for x in rest)
                has_str = any(isinstance(x, str) for x in rest)
                if has_list and has_str:
                    errors.append(f"Folder {item[0]!r} mixes flat items and sub-page arrays.")
                if has_list:
                    for s_idx, sub in enumerate(rest, start=1):
                        if len(sub) > MAX_APPS_PER_FOLDER_PAGE:
                            errors.append(
                                f"Folder {item[0]!r} sub-page {s_idx} has {len(sub)} items (max 9)."
                            )
                elif len(rest) > MAX_APPS_PER_FOLDER_PAGE:
                    errors.append(
                        f"Flat folder {item[0]!r} has {len(rest)} items (must be nested if > 9)."
                    )
    return errors


DEFAULT_GEMINI_MODEL = "gemini-4-neon"


def resolve_gemini_model(cli_model: str | None = None) -> str:
    """Resolve Gemini model: --model flag -> GEMINI_MODEL env var -> default."""
    model = (cli_model or os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
    if model.startswith("models/"):
        model = model[len("models/") :]
    return model


def classify_with_gemini(
    unmapped_apps: list[dict[str, str]],
    existing_folders: dict[str, list[str]],
    new_folders: list[str],
    model: str | None = None,
    batch_size: int = 25,
    max_retries: int = 3,
) -> dict[str, str]:
    """Batched Gemini API classification using GEMINI_API_KEY + GEMINI_MODEL/--model."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key or not unmapped_apps:
        return {}

    resolved_model = resolve_gemini_model(model)
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{resolved_model}:generateContent"
    )

    all_results: dict[str, str] = {}
    known_new_folders = list(new_folders)
    batches = [
        unmapped_apps[i : i + batch_size]
        for i in range(0, len(unmapped_apps), batch_size)
    ]

    for b_idx, batch in enumerate(batches, start=1):
        prompt = (
            "You are an expert iPhone Home Screen organizer.\n"
            "Organize each loose iOS app into the most logical, meaningful folder:\n"
            "1. Prefer assigning an app to one of the user's EXISTING folders whenever it clearly fits "
            "(infer each folder's exact theme from the sample apps inside it, and match its exact name & casing).\n"
            "2. For apps that do not cleanly fit any existing folder, group related apps (at least 2 apps per "
            "new folder when possible) into concise, meaningful new folder names (2-3 words max), reusing "
            "previously suggested/created new folder names where they fit.\n"
            "3. Return ONLY a valid JSON object mapping each bundleIdentifier -> folderName.\n\n"
            f"Existing folders (name -> sample apps): {json.dumps(existing_folders, ensure_ascii=False)}\n"
            f"Suggested/created new folders: {json.dumps(known_new_folders, ensure_ascii=False)}\n"
            f"Loose apps to classify: {json.dumps(batch, ensure_ascii=False)}\n"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        data_bytes = json.dumps(payload).encode("utf-8")

        batch_result: dict[str, str] = {}
        for attempt in range(max_retries):
            req = urllib.request.Request(
                url,
                data=data_bytes,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                method="POST",
            )
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                parts = body["candidates"][0]["content"]["parts"]
                text = next(
                    (p["text"] for p in reversed(parts) if "text" in p and not p.get("thought")),
                    "",
                )
                parsed = json.loads(text)
                batch_result = {k: str(v) for k, v in parsed.items() if isinstance(k, str)}
                print(
                    f"[{resolved_model}] Batch {b_idx}/{len(batches)}: classified "
                    f"{len(batch_result)}/{len(batch)} apps ({time.monotonic() - t0:.1f}s)",
                    file=sys.stderr,
                )
                break
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if exc.code == 429:
                    raise RateLimitError(
                        f"Gemini API rate limited (HTTP 429) on `{resolved_model}` at {url}: {err_body[:300]}"
                    ) from exc
                if 500 <= exc.code < 600 and attempt < max_retries - 1:
                    delay = 2**attempt
                    print(
                        f"[warn] HTTP {exc.code} on `{resolved_model}` batch {b_idx}; retrying in {delay}s...",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
                    continue
                print(
                    f"[warn] HTTP {exc.code} on `{resolved_model}` batch {b_idx} ({err_body[:200]}); "
                    "falling back to keyword rules for this batch.",
                    file=sys.stderr,
                )
                break
            except (TimeoutError, urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
                if isinstance(exc, TimeoutError) and attempt < max_retries - 1:
                    delay = 2**attempt
                    print(
                        f"[warn] Timeout on `{resolved_model}` batch {b_idx}; retrying in {delay}s...",
                        file=sys.stderr,
                    )
                    time.sleep(delay)
                    continue
                print(
                    f"[warn] Gemini batch {b_idx} skipped ({exc}); using keyword fallback.",
                    file=sys.stderr,
                )
                break

        all_results.update(batch_result)
        for folder in batch_result.values():
            if folder not in existing_folders and folder not in known_new_folders:
                known_new_folders.append(folder)

    return all_results


def classify_with_keywords(
    bid: str,
    app_map: dict[str, dict[str, str]],
    keyword_fallbacks: list[dict[str, Any]],
) -> str:
    """Fallback classifier using app display name, iTunes title, and bundle ID."""
    haystack = f"{app_label(bid, app_map)} {bid}".lower()
    for rule in keyword_fallbacks:
        for kw in rule.get("keywords", []):
            if kw.lower() in haystack:
                return rule["folder"]
    return "Other Apps"


def cmd_snapshot(args: argparse.Namespace) -> None:
    """Fetch and back up current iPhone layout & installed apps."""
    ensure_configurator_gui_closed()
    cfgutil = find_cfgutil()
    paired_res = subprocess.run([cfgutil, "get", "isPaired"], capture_output=True, text=True)
    paired_out = paired_res.stdout.strip().lower()
    if paired_out == "no":
        raise RuntimeError(
            "iPhone is not paired/unlocked. Unlock your iPhone, tap Trust, and retry."
        )

    workdir = Path(args.workdir).expanduser().resolve()
    backups_dir = workdir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

    layout = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True))
    installed_apps = json.loads(
        run_cfgutil(["--format", "JSON", "get", "installedApps"], expect_json=True)
    )

    layout_backup = backups_dir / f"layout_{ts}.json"
    apps_backup = backups_dir / f"installed_apps_{ts}.json"
    save_json(layout_backup, layout)
    save_json(apps_backup, installed_apps)
    save_json(workdir / "current_layout.json", layout)
    save_json(workdir / "installed_apps.json", installed_apps)

    print(f"Snapshot complete ({len(layout) - 1} Home Screen pages, {len(collect_all_items(layout))} items).")
    print(f"Layout backup: {layout_backup}")
    print(f"Current layout: {workdir / 'current_layout.json'}")
    print(f"Installed apps: {workdir / 'installed_apps.json'}")


def cmd_inspect(args: argparse.Namespace) -> None:
    """Write a compact JSON summary of existing folders and loose apps for AI categorization."""
    workdir = Path(args.workdir).expanduser().resolve()
    layout = load_json(Path(args.layout) if args.layout else workdir / "current_layout.json")
    installed_raw = load_json(Path(args.apps) if args.apps else workdir / "installed_apps.json")
    app_map = parse_installed_apps(installed_raw)

    folders_summary: list[dict[str, Any]] = []
    loose_by_page: dict[str, list[dict[str, str]]] = {}

    for p_idx, page in enumerate(layout[1:], start=1):
        p_loose: list[dict[str, str]] = []
        for item in page:
            if isinstance(item, list):
                fname, fitems = flatten_folder(item)
                folders_summary.append({
                    "name": fname,
                    "page": p_idx,
                    "count": len(fitems),
                    "sample_apps": [app_label(b, app_map) for b in fitems[:12]],
                })
            else:
                info = app_map.get(item, {})
                p_loose.append({
                    "bundleIdentifier": item,
                    "displayName": info.get("displayName", APPLE_BUILTIN_NAMES.get(item, item)),
                    "itunesName": info.get("itunesName", ""),
                })
        if p_loose:
            loose_by_page[str(p_idx)] = p_loose

    summary = {
        "stats": {
            "home_screen_pages": len(layout) - 1,
            "dock_count": len(layout[0]),
            "existing_folder_count": len(folders_summary),
            "loose_item_count": sum(len(v) for v in loose_by_page.values()),
            "total_items": len(collect_all_items(layout)),
        },
        "dock": [{"bundleIdentifier": b, "label": app_label(b, app_map)} for b in layout[0]],
        "existing_folders": folders_summary,
        "loose_items_by_page": loose_by_page,
    }

    out_path = Path(args.output) if args.output else workdir / "inspection_summary.json"
    save_json(out_path, summary)
    print(f"Inspection summary written to: {out_path}")
    print(json.dumps(summary["stats"], indent=2))


def build_plan(
    layout: list[list[Any]],
    app_map: dict[str, dict[str, str]],
    rules: dict[str, Any],
    include_page1: bool = False,
    use_gemini: bool = False,
    gemini_model: str | None = None,
    reclassify: bool = False,
) -> tuple[list[list[Any]], str, dict[str, Any]]:
    """Compute the proposed layout and a markdown dry-run report."""
    keep_pages = set(rules.get("keep_untouched_pages", [0, 1]))
    if include_page1:
        keep_pages.discard(1)
    keep_pages.add(0)

    keep_items = set(rules.get("keep_untouched_items", ["/"]))
    assignments_map: dict[str, str] = {} if reclassify else dict(rules.get("assignments", {}))
    configured_new_folders: list[str] = list(rules.get("new_folders", []))
    keyword_fallbacks: list[dict[str, Any]] = list(rules.get("keyword_fallbacks", []))

    existing_folders: dict[str, tuple[int, int, list[Any]]] = {}
    existing_folder_samples: dict[str, list[str]] = {}
    for p_idx, page in enumerate(layout):
        if p_idx == 0:
            continue
        for i_idx, item in enumerate(page):
            if isinstance(item, list):
                fname, fitems = flatten_folder(item)
                if fname not in existing_folders:
                    existing_folders[fname] = (p_idx, i_idx, item)
                    existing_folder_samples[fname] = [app_label(b, app_map) for b in fitems[:12]]

    loose_candidates: list[tuple[int, str]] = []
    untouched_loose: list[tuple[int, str]] = []
    for p_idx, page in enumerate(layout):
        if p_idx == 0:
            continue
        for item in page:
            if isinstance(item, list):
                continue
            if p_idx in keep_pages or item in keep_items or not isinstance(item, str):
                untouched_loose.append((p_idx, item))
            elif item.startswith("/") or item.startswith("http://") or item.startswith("https://"):
                untouched_loose.append((p_idx, item))
            else:
                loose_candidates.append((p_idx, item))

    unmapped = [
        {"bundleIdentifier": bid, "name": app_label(bid, app_map)}
        for _, bid in loose_candidates
        if bid not in assignments_map
    ]
    if unmapped and use_gemini:
        assignments_map.update(
            classify_with_gemini(
                unmapped,
                existing_folder_samples,
                configured_new_folders,
                model=gemini_model,
            )
        )

    for _, bid in loose_candidates:
        if bid not in assignments_map:
            assignments_map[bid] = classify_with_keywords(bid, app_map, keyword_fallbacks)

    moves_to_existing: dict[str, list[tuple[int, str]]] = defaultdict(list)
    moves_to_new: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for orig_page, bid in loose_candidates:
        target = assignments_map[bid]
        if target in existing_folders:
            moves_to_existing[target].append((orig_page, bid))
        else:
            moves_to_new[target].append((orig_page, bid))

    proposed: list[list[Any]] = [copy.deepcopy(layout[0])]
    untouched_set = set(untouched_loose)

    preserved_pages: list[list[Any]] = []
    for p_idx, page in enumerate(layout[1:], start=1):
        new_page: list[Any] = []
        for item in page:
            if isinstance(item, list):
                fname, fitems = flatten_folder(item)
                added = [bid for _, bid in moves_to_existing.get(fname, [])]
                if added and existing_folders[fname][0] == p_idx:
                    new_page.append(encode_folder(fname, [*fitems, *added], original_folder=item))
                else:
                    new_page.append(copy.deepcopy(item))
            elif (p_idx, item) in untouched_set:
                new_page.append(item)
        if new_page:
            preserved_pages.append(new_page)

    ordered_new_names = [n for n in configured_new_folders if n in moves_to_new]
    for n in moves_to_new:
        if n not in ordered_new_names:
            ordered_new_names.append(n)

    new_folder_nodes = [
        encode_folder(fname, [bid for _, bid in moves_to_new[fname]])
        for fname in ordered_new_names
    ]

    special_trailing_items: list[str] = []
    cleaned_pages: list[list[Any]] = []
    for p_idx, page in enumerate(preserved_pages, start=1):
        if p_idx > 1 and all(not isinstance(x, list) for x in page):
            special_trailing_items.extend(page)
        else:
            cleaned_pages.append(page)

    for node in new_folder_nodes:
        if len(cleaned_pages) >= 2 and len(cleaned_pages[-1]) < MAX_ITEMS_PER_PAGE:
            cleaned_pages[-1].append(node)
        else:
            cleaned_pages.append([node])

    for special in special_trailing_items:
        if len(cleaned_pages) >= 2 and len(cleaned_pages[-1]) < MAX_ITEMS_PER_PAGE:
            cleaned_pages[-1].append(special)
        else:
            cleaned_pages.append([special])

    proposed.extend(cleaned_pages)

    errors = validate_layout(layout, proposed)
    if errors:
        raise ValueError("Layout validation failed:\n- " + "\n- ".join(errors))

    total_moved_existing = sum(len(v) for v in moves_to_existing.values())
    total_moved_new = sum(len(v) for v in moves_to_new.values())

    lines: list[str] = [
        "# iPhone Home Screen Reorganization — Dry-Run Preview",
        "",
        "## Summary",
        f"- **Home Screen pages:** {len(layout) - 1} → **{len(proposed) - 1}**",
        f"- **Apps moved into existing folders:** **{total_moved_existing}** (across {len(moves_to_existing)} folders)",
        f"- **New folders to create:** **{len(ordered_new_names)}** (containing **{total_moved_new}** apps)",
        f"- **Untouched items:** Dock ({len(layout[0])} apps) + {len(untouched_loose)} loose items",
        f"- **Integrity check:** PASSED ({len(collect_all_items(layout))} items in → {len(collect_all_items(proposed))} items out)",
        "",
        "## 1. Apps Moving into Existing Folders",
        "",
    ]

    for fname in sorted(moves_to_existing.keys(), key=lambda s: s.lower()):
        items = moves_to_existing[fname]
        orig_p, _, orig_node = existing_folders[fname]
        _, orig_fitems = flatten_folder(orig_node)
        lines.append(
            f"### `{fname}` (Page {orig_p}: {len(orig_fitems)} → {len(orig_fitems) + len(items)} apps)"
        )
        for p_idx, bid in items:
            lines.append(f"- **{app_label(bid, app_map)}** (`{bid}`) — from Page {p_idx}")
        lines.append("")

    lines.extend(["## 2. Newly Created Folders", ""])
    for fname in ordered_new_names:
        items = moves_to_new[fname]
        lines.append(f"### `{fname}` ({len(items)} apps)")
        for p_idx, bid in items:
            lines.append(f"- **{app_label(bid, app_map)}** (`{bid}`) — from Page {p_idx}")
        lines.append("")

    lines.extend([
        "## 3. Left Untouched",
        f"- **Dock:** {', '.join(app_label(b, app_map) for b in layout[0])}",
        f"- **Page 1 loose apps ({sum(1 for p, _ in untouched_loose if p == 1)}):** "
        + ", ".join(app_label(b, app_map) for p, b in untouched_loose if p == 1),
    ])
    other_untouched = [(p, b) for p, b in untouched_loose if p != 1]
    if other_untouched:
        lines.append(
            "- **Other preserved items:** "
            + ", ".join(f"`{b}` (from Page {p})" for p, b in other_untouched)
        )

    stats = {
        "pages_before": len(layout) - 1,
        "pages_after": len(proposed) - 1,
        "moved_existing": total_moved_existing,
        "existing_folders_touched": len(moves_to_existing),
        "new_folders_created": len(ordered_new_names),
        "moved_new": total_moved_new,
        "untouched_loose": len(untouched_loose),
        "total_items": len(collect_all_items(proposed)),
    }
    return proposed, "\n".join(lines) + "\n", stats


def cmd_plan(args: argparse.Namespace) -> None:
    """Generate dry-run proposed_layout.json and dry_run_report.md."""
    workdir = Path(args.workdir).expanduser().resolve()
    if args.live:
        cmd_snapshot(args)

    layout_path = Path(args.layout) if args.layout else workdir / "current_layout.json"
    apps_path = Path(args.apps) if args.apps else workdir / "installed_apps.json"
    if args.rules:
        rules_path = Path(args.rules)
    elif (workdir / "categorization_rules.json").exists():
        rules_path = workdir / "categorization_rules.json"
    else:
        rules_path = DEFAULT_RULES_TEMPLATE

    layout = load_json(layout_path)
    installed_raw = load_json(apps_path)
    rules = load_json(rules_path)
    app_map = parse_installed_apps(installed_raw)

    proposed, report, stats = build_plan(
        layout=layout,
        app_map=app_map,
        rules=rules,
        include_page1=args.include_page1,
        use_gemini=args.use_gemini,
        gemini_model=args.model,
        reclassify=args.reclassify,
    )

    out_layout = Path(args.output) if args.output else workdir / "proposed_layout.json"
    out_report = Path(args.report) if args.report else workdir / "dry_run_report.md"
    save_json(out_layout, proposed)
    out_report.write_text(report, encoding="utf-8")

    print("Dry-run plan generated (NO changes made to your iPhone).")
    print(json.dumps(stats, indent=2))
    print(f"Proposed layout: {out_layout}")
    print(f"Dry-run report:  {out_report}")


def cmd_apply(args: argparse.Namespace) -> None:
    """Take pre-apply backup, validate invariants, apply layout, and verify live state."""
    ensure_configurator_gui_closed()
    workdir = Path(args.workdir).expanduser().resolve()
    proposed_path = Path(args.layout) if args.layout else workdir / "proposed_layout.json"
    if not proposed_path.exists():
        raise FileNotFoundError(f"Proposed layout not found: {proposed_path}. Run `plan` first.")

    proposed = load_json(proposed_path)
    live_before = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True))

    backups_dir = workdir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    pre_apply_backup = backups_dir / f"pre_apply_layout_{ts}.json"
    save_json(pre_apply_backup, live_before)
    print(f"Saved pre-apply safety backup: {pre_apply_backup}")

    errors = validate_layout(live_before, proposed)
    if errors and not args.force:
        raise RuntimeError(
            "Safety check failed against live iPhone layout:\n- "
            + "\n- ".join(errors)
            + "\nRe-run `plan --live` to regenerate against the latest device state."
        )

    if not args.yes:
        ans = input(f"Apply {proposed_path.name} to your connected iPhone? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted — no changes were applied.")
            return

    cfg_args = ["set-icon-layout"]
    if args.force:
        cfg_args.append("--force")
    cfg_args.append(str(proposed_path))
    run_cfgutil(cfg_args)

    # Post-apply live verification (also detects App Library apps surfaced by iOS)
    live_after = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True))
    before_ids = set(collect_all_items(live_before))
    after_ids = set(collect_all_items(live_after))
    surfaced = sorted(after_ids - before_ids)

    verification = {
        "pages_after": len(live_after) - 1,
        "dock_count": len(live_after[0]),
        "total_items_after": len(collect_all_items(live_after)),
        "surfaced_app_library_items": surfaced,
        "pre_apply_backup": str(pre_apply_backup),
    }
    verify_path = Path(args.output) if args.output else workdir / "last_apply_verification.json"
    save_json(verify_path, verification)

    print("Done! iPhone Home Screen updated and verified.")
    print(json.dumps(verification, indent=2))
    print(f"Verification written to: {verify_path}")
    print(f"Undo command: uv run {Path(__file__)} restore --backup {pre_apply_backup}")


def cmd_restore(args: argparse.Namespace) -> None:
    """Restore a saved layout backup JSON back to the connected iPhone."""
    ensure_configurator_gui_closed()
    backup_path = Path(args.backup).expanduser().resolve()
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")
    run_cfgutil(["set-icon-layout", str(backup_path)])
    print(f"Restored Home Screen layout from: {backup_path}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="iPhone Home Screen folder organizer via Apple Configurator cfgutil."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snapshot", help="Fetch and back up current iPhone layout & installed apps.")
    p_snap.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory for backups & state.")
    p_snap.set_defaults(func=cmd_snapshot)

    p_insp = sub.add_parser("inspect", help="Export compact JSON of existing folders & loose apps.")
    p_insp.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_insp.add_argument("--layout", default=None, help="Override input layout JSON path.")
    p_insp.add_argument("--apps", default=None, help="Override installed apps JSON path.")
    p_insp.add_argument("--output", default=None, help="Output inspection summary JSON path.")
    p_insp.set_defaults(func=cmd_inspect)

    p_plan = sub.add_parser("plan", help="Generate dry-run preview report and proposed_layout.json.")
    p_plan.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_plan.add_argument("--live", action="store_true", help="Snapshot live iPhone before planning.")
    p_plan.add_argument("--layout", default=None, help="Override input layout JSON path.")
    p_plan.add_argument("--apps", default=None, help="Override installed apps JSON path.")
    p_plan.add_argument("--rules", default=None, help="Categorization rules JSON path.")
    p_plan.add_argument("--output", default=None, help="Output proposed layout JSON path.")
    p_plan.add_argument("--report", default=None, help="Output dry-run markdown report path.")
    p_plan.add_argument("--include-page1", action="store_true", help="Also organize loose apps on Page 1.")
    p_plan.add_argument(
        "--use-gemini",
        action="store_true",
        help="Use Gemini API (requires GEMINI_API_KEY) to classify unmapped apps.",
    )
    p_plan.add_argument(
        "--model",
        default=None,
        help="Gemini model ID override (defaults to GEMINI_MODEL env var, or gemini-4-neon).",
    )
    p_plan.add_argument(
        "--reclassify",
        action="store_true",
        help="Ignore static assignments in rules and reclassify all loose apps fresh (great with --use-gemini).",
    )
    p_plan.set_defaults(func=cmd_plan)

    p_apply = sub.add_parser("apply", help="Back up, validate, apply layout, and verify live iPhone.")
    p_apply.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_apply.add_argument("--layout", default=None, help="Proposed layout JSON to apply.")
    p_apply.add_argument("--output", default=None, help="Output verification JSON path.")
    p_apply.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt.")
    p_apply.add_argument("--force", action="store_true", help="Pass --force to cfgutil set-icon-layout.")
    p_apply.set_defaults(func=cmd_apply)

    p_restore = sub.add_parser("restore", help="Restore a saved layout backup JSON to the iPhone.")
    p_restore.add_argument("--backup", required=True, help="Path to a backup layout JSON file.")
    p_restore.set_defaults(func=cmd_restore)

    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
