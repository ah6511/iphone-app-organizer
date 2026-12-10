#!/usr/bin/env python3
"""
iPhone Home Screen Folder Organizer CLI (macOS + Apple Configurator cfgutil).

Safely snapshots, inspects, plans (dry-run), applies, verifies, and restores
iPhone Home Screen folder layouts over USB without jailbreaking or MDM.
Enriches apps with official iOS App Store metadata (title, genres, description)
to dynamically infer meaningful new folder names without hardcoded folder lists.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_RULES_TEMPLATE = SKILL_DIR / "resources" / "default_rules.json"
DEFAULT_WORKDIR = Path.home() / ".local" / "share" / "iphone-app-organizer"

MAX_ITEMS_PER_PAGE = 24
MAX_APPS_PER_FOLDER_PAGE = 9
ITUNES_BATCH_SIZE = 40
FALLBACK_STOREFRONTS = ("cn", "gb", "ca", "jp")

# Built-in Apple apps metadata (displayName, primaryGenre, concise description)
APPLE_BUILTIN_METADATA: dict[str, tuple[str, str, str]] = {
    "com.apple.mobilephone": ("Phone", "Utilities", "Phone calls, keypad, contacts, and voicemail."),
    "com.apple.mobilemail": ("Mail", "Productivity", "Email client for reading, composing, and managing inbox messages."),
    "com.apple.mobilesafari": ("Safari", "Utilities", "Web browser for searching and browsing websites privately."),
    "com.apple.mobiletimer": ("Clock", "Utilities", "World clock, alarms, stopwatch, and timers."),
    "com.apple.Preferences": ("Settings", "Utilities", "System settings, Wi-Fi, Bluetooth, notifications, and device configuration."),
    "com.apple.Maps": ("Apple Maps", "Navigation", "Turn-by-turn GPS navigation, traffic, transit directions, and local maps."),
    "com.apple.camera": ("Camera", "Photo & Video", "Capture photos, portraits, panoramas, and videos."),
    "com.apple.mobileslideshow": ("Photos", "Photo & Video", "Photo and video library, memories, albums, and editing."),
    "com.apple.mobilenotes": ("Notes", "Productivity", "Note-taking, checklists, scanned documents, and quick memos."),
    "com.apple.MobileSMS": ("Messages", "Social Networking", "Text messaging, iMessage chats, group conversations, and media sharing."),
    "com.apple.calculator": ("Calculator", "Utilities", "Standard, scientific, and math notes calculator."),
    "com.apple.news": ("Apple News", "News", "Breaking news, journalism, newspapers, and magazines."),
    "com.apple.AppStore": ("App Store", "Utilities", "Discover, download, and update iOS apps and games."),
    "com.apple.MobileStore": ("iTunes Store", "Entertainment", "Purchase music, movies, TV shows, and ringtones."),
    "com.apple.iBooks": ("Apple Books", "Books", "Read ebooks, audiobooks, and PDFs in your digital library."),
    "com.apple.Health": ("Health", "Health & Fitness", "Health records, medical ID, sleep, medications, and wellness metrics."),
    "com.apple.Bridge": ("Watch", "Utilities", "Pair, configure, and manage Apple Watch faces and notifications."),
    "com.apple.mobilecal": ("Calendar", "Productivity", "Schedule meetings, events, appointments, and calendar reminders."),
    "com.apple.DocumentsApp": ("Files", "Productivity", "Browse, organize, and share files across iCloud Drive and local storage."),
    "com.apple.freeform": ("Freeform", "Productivity", "Collaborative whiteboard canvas for brainstorming, diagrams, and notes."),
    "com.apple.Translate": ("Translate", "Reference", "Real-time voice, text, and camera language translation."),
    "com.apple.podcasts": ("Podcasts", "Entertainment", "Discover, subscribe, and listen to audio podcasts and shows."),
    "com.apple.shortcuts": ("Shortcuts", "Productivity", "Automate tasks and build custom multi-step workflows."),
    "com.apple.Passwords": ("Passwords", "Utilities", "Password manager for passwords, passkeys, verification codes, and Wi-Fi security."),
    "com.apple.Fitness": ("Fitness", "Health & Fitness", "Track workouts, activity rings, running, and guided fitness sessions."),
    "com.apple.journal": ("Journal", "Lifestyle", "Personal diary and daily journaling with photos, locations, and reflections."),
    "com.apple.reminders": ("Reminders", "Productivity", "To-do lists, grocery lists, tasks, and location-based alerts."),
    "com.apple.Preview": ("Preview", "Productivity", "View, annotate, sign, and mark up PDFs and images."),
    "com.apple.games": ("Apple Games", "Games", "Discover games, track achievements, and play with friends."),
    "com.apple.GenerativePlaygroundApp": ("Image Playground", "Graphics & Design", "Create generative AI illustrations and images from prompts."),
    "com.apple.Magnifier": ("Magnifier", "Utilities", "Zoom in on text and objects using the camera as a magnifying glass."),
    "com.apple.compass": ("Compass", "Navigation", "Magnetic compass heading, coordinates, and elevation."),
    "com.apple.tips": ("Tips", "Reference", "User guides and helpful tips for iPhone and iOS features."),
    "com.apple.VoiceMemos": ("Voice Memos", "Utilities", "Audio recorder for voice notes, lectures, and interviews."),
    "com.apple.MobileAddressBook": ("Contacts", "Productivity", "Address book for phone numbers, emails, and contact cards."),
    "com.apple.findmy": ("Find My", "Utilities", "Locate lost devices, AirTags, and share live location with friends and family."),
    "com.apple.Passbook": ("Wallet", "Finance", "Digital wallet for credit cards, debit cards, boarding passes, tickets, and Apple Pay."),
    "com.apple.Home": ("Home", "Lifestyle", "Control HomeKit smart home lights, locks, thermostats, and cameras."),
    "com.apple.tv": ("Apple TV", "Entertainment", "Stream movies, original series, live sports, and TV shows."),
    "com.apple.facetime": ("FaceTime", "Social Networking", "Video and audio calling with SharePlay."),
    "com.apple.measure": ("Measure", "Utilities", "Augmented reality tape measure and spirit level."),
    "com.apple.Music": ("Apple Music", "Music", "Stream songs, albums, playlists, and live radio stations."),
    "com.apple.stocks": ("Stocks", "Finance", "Track stock market quotes, charts, financial news, and earnings."),
    "com.apple.weather": ("Weather", "Weather", "Hourly and 10-day weather forecasts, radar maps, and air quality."),
}

APPLE_BUILTIN_NAMES: dict[str, str] = {
    bid: meta[0] for bid, meta in APPLE_BUILTIN_METADATA.items()
}

# Normalization map from raw iOS App Store genre names to clean Home Screen folder names
APPSTORE_GENRE_TO_FOLDER: dict[str, str] = {
    "Games": "Games",
    "Game": "Games",
    "Productivity": "Productivity",
    "Utilities": "Utilities",
    "Finance": "Finance",
    "Travel": "Travel",
    "Shopping": "Shopping",
    "Health & Fitness": "Health & Fitness",
    "Medical": "Healthcare",
    "Food & Drink": "Food & Dining",
    "Music": "Music & Audio",
    "Entertainment": "Entertainment",
    "Photo & Video": "Photo & Video",
    "Social Networking": "Social",
    "Stickers": "Social",
    "Sticker": "Social",
    "Business": "Business",
    "Education": "Education",
    "Books": "Books & Reading",
    "Book": "Books & Reading",
    "Reference": "Reference",
    "News": "News & Magazines",
    "Magazines & Newspapers": "News & Magazines",
    "Magazine & Newspaper": "News & Magazines",
    "Navigation": "Navigation & Transit",
    "Sports": "Sports",
    "Weather": "Weather",
    "Developer Tools": "Developer Tools",
    "Developer Tool": "Developer Tools",
    "Graphics & Design": "Graphics & Design",
    "Lifestyle": "Lifestyle",
}

# Broader umbrella folders used ONLY to consolidate single-app newly inferred folders
SINGLETON_UMBRELLA_FALLBACK: dict[str, tuple[str, ...]] = {
    "Travel eSIM": ("Travel", "Utilities"),
    "Passwords & Security": ("Utilities", "Productivity"),
    "Browsers & Search": ("Utilities", "Productivity"),
    "Network & VPN": ("Utilities", "Productivity"),
    "Smart Home": ("Lifestyle", "Utilities"),
    "Banking & Wallet": ("Finance",),
    "Investing & Crypto": ("Finance",),
    "Navigation & Transit": ("Travel", "Utilities"),
    "Healthcare": ("Health & Fitness",),
    "Music & Audio": ("Entertainment",),
    "Video & Streaming": ("Entertainment",),
    "News & Magazines": ("Books & Reading", "Entertainment"),
    "Reference": ("Education", "Books & Reading", "Utilities"),
    "Developer Tools": ("Productivity", "Utilities"),
    "Graphics & Design": ("Photo & Video", "Productivity"),
    "Team & Work": ("Business", "Productivity"),
    "Business": ("Productivity",),
    "Sports": ("Health & Fitness", "Entertainment"),
    "Weather": ("Utilities",),
    "Lifestyle": ("Utilities",),
}

# Semantic sub-themes inferred from App Name + App Store Description.
# Each entry: (inferred_folder_name, broader_fallback_genre, keyword_phrases)
DESCRIPTION_TOPIC_PROFILES: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "AI Tools",
        "Productivity",
        (
            "ai assistant", "ai chat", "chatbot", "chatgpt", "claude", "gemini",
            "copilot", "notebooklm", "perplexity", "large language model", "llm",
            "generative ai", "ai agent",
        ),
    ),
    (
        "Travel eSIM",
        "Travel",
        ("esim", "roaming data", "international data plan", "travel data", "virtual sim"),
    ),
    (
        "Passwords & Security",
        "Utilities",
        (
            "password manager", "passkey", "passkeys", "authenticator", "two-factor",
            "2fa", "totp", "verification codes", "1password", "bitwarden", "lastpass",
            "password vault",
        ),
    ),
    (
        "Browsers & Search",
        "Utilities",
        (
            "web browser", "private browser", "mobile browser", "search engine",
            "browse the web", "ad blocker browser",
        ),
    ),
    (
        "Smart Home",
        "Lifestyle",
        (
            "smart home", "homekit", "thermostat", "smart thermostat", "doorbell",
            "video doorbell", "home security", "smart lights", "smart plug",
            "smart bulb", "robot vacuum", "home automation", "security camera",
            "garage door", "smart appliance", "hvac",
        ),
    ),
    (
        "Network & VPN",
        "Utilities",
        (
            "vpn", "virtual private network", "wireguard", "openvpn", "encrypted tunnel",
            "network scanner", "wifi analyzer", "speed test", "dns", "ssh client",
        ),
    ),
    (
        "Banking & Wallet",
        "Finance",
        (
            "mobile banking", "checking account", "savings account", "credit card",
            "debit card", "digital wallet", "send money", "peer-to-peer payment",
            "zelle", "wire transfer", "deposit checks",
        ),
    ),
    (
        "Investing & Crypto",
        "Finance",
        (
            "brokerage", "stock trading", "invest in stocks", "etf", "mutual funds",
            "portfolio", "options trading", "cryptocurrency", "crypto wallet", "bitcoin",
            "defi", "retirement account",
        ),
    ),
    (
        "Navigation & Transit",
        "Navigation",
        (
            "turn-by-turn", "gps navigation", "public transit", "subway", "rideshare",
            "hail a ride", "parking", "parkmobile", "pay for parking", "ev charging",
            "charging stations", "toll", "carplay",
        ),
    ),
    (
        "Healthcare",
        "Medical",
        (
            "telehealth", "medical records", "mychart", "patient portal", "prescription",
            "pharmacy", "doctor appointment", "urgent care", "health insurance",
            "lab results", "clinic",
        ),
    ),
    (
        "Health & Fitness",
        "Health & Fitness",
        (
            "workout", "workouts", "fitness tracker", "running", "cycling", "hiking",
            "trail", "pickleball", "tennis", "golf", "yoga", "meditation", "calorie",
            "gym", "strength training",
        ),
    ),
    (
        "Books & Reading",
        "Books",
        (
            "ebook", "ebooks", "audiobook", "audiobooks", "kindle", "e-reader",
            "public library", "borrow books", "manga", "webtoon", "comic books",
        ),
    ),
    (
        "Music & Audio",
        "Music",
        (
            "music streaming", "podcast", "podcasts", "live radio", "radio stations",
            "playlists", "lossless audio", "song lyrics",
        ),
    ),
    (
        "Video & Streaming",
        "Entertainment",
        (
            "stream movies", "watch movies", "tv shows", "live tv", "original series",
            "box office", "movie tickets",
        ),
    ),
    (
        "Food & Dining",
        "Food & Drink",
        (
            "food delivery", "order food", "restaurant reservations", "takeout",
            "menu", "dining", "coffee", "recipes", "meal kit", "wine",
        ),
    ),
    (
        "Travel",
        "Travel",
        (
            "book flights", "boarding pass", "airline", "hotel booking", "hotels",
            "vacation rental", "cruise", "airport lounge", "flight tracker",
            "car rental", "travel itinerary",
        ),
    ),
    (
        "Shopping",
        "Shopping",
        (
            "online shopping", "marketplace", "coupons", "cashback", "promo codes",
            "grocery delivery", "wholesale", "buy and sell", "track packages",
        ),
    ),
    (
        "Team & Work",
        "Business",
        (
            "video conferencing", "team chat", "workplace", "enterprise", "jira",
            "confluence", "project management", "collaborate with your team",
        ),
    ),
]

# Conservative synonym groups for matching inferred topics to a user's existing folder names
EXISTING_FOLDER_SYNONYMS: dict[str, tuple[str, ...]] = {
    "AI Tools": ("ai", "ai tools", "artificial intelligence"),
    "Banking & Wallet": ("account", "accounts", "bank", "banking", "wallet", "cards", "中国银行"),
    "Investing & Crypto": ("finance", "investing", "investments", "stocks", "crypto", "trading"),
    "Finance": ("finance", "financial", "money", "banking", "account"),
    "Healthcare": ("medical", "health", "healthcare", "doctor", "pharmacy"),
    "Health & Fitness": ("fitness", "sports & fitness", "workout", "workouts", "exercise", "sports", "health & fitness"),
    "Smart Home": ("home", "smart home", "home/appliance", "appliances", "iot"),
    "Food & Dining": ("dining", "food", "food & drink", "Food & Dining", "restaurants", "eat"),
    "Navigation & Transit": ("navigation", "transit", "maps", "car", "auto", "driving", "transportation"),
    "Books & Reading": ("books", "reading", "reading & books", "ebooks", "audiobooks"),
    "Music & Audio": ("music", "audio", "podcasts", "music & audio"),
    "Video & Streaming": ("entertainment", "video", "movies", "tv", "streaming"),
    "Entertainment": ("entertainment", "media", "fun"),
    "Team & Work": ("business", "work", "office", "enterprise"),
    "Business": ("business", "work", "office"),
    "Social": ("social", "chat", "messaging", "communication"),
    "News & Magazines": ("news", "magazines", "reading"),
    "Passwords & Security": ("security", "passwords", "passwords & security", "auth"),
    "Browsers & Search": ("browsers", "browser", "browsers & search"),
    "Network & VPN": ("network", "vpn", "utilities"),
}

STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "your", "you", "from", "that", "this", "are",
    "can", "all", "app", "apps", "ios", "iphone", "ipad", "apple", "more",
    "new", "get", "use", "using", "make", "one", "any", "into", "out", "our",
    "now", "free", "easy", "best", "most", "way", "time", "day", "every",
    "stay", "keep", "find", "help", "need", "just", "over", "also", "have",
    "has", "will", "its", "their", "them", "they", "who", "what", "when",
    "where", "how", "why", "than", "then", "only", "even", "right", "like",
    "world", "life", "experience", "features", "feature", "designed", "built",
    "official", "version", "support", "access", "manage", "discover", "create",
    "share", "connect", "track", "view", "check", "fast", "simple", "secure",
})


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


CFGUTIL_TIMEOUT_SECONDS = 180


def run_cfgutil(
    args: list[str],
    expect_json: bool = False,
    ecid: str | None = None,
    timeout: int = CFGUTIL_TIMEOUT_SECONDS,
) -> str:
    """
    Run cfgutil and return stdout. Handles cfgutil's quirk of returning exit code 1 with valid JSON.
    When `ecid` is given, the command is scoped to that single device via `cfgutil -e <ECID>`.
    """
    cfgutil = find_cfgutil()
    cmd = [cfgutil]
    if ecid:
        cmd += ["-e", ecid]
    cmd += args
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"cfgutil {' '.join(args)} timed out after {timeout}s. Quit Apple Configurator (⌘Q), "
            "keep the iPhone unlocked and connected over USB, and retry."
        ) from exc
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


def normalize_ecid(value: Any) -> str:
    """Normalize an ECID ("0x1A2B", "0x1a2b", decimal, or bare hex) for comparison."""
    s = str(value).strip().lower()
    try:
        if s.startswith("0x"):
            return hex(int(s, 16))
        if s.isdigit():
            return hex(int(s, 10))
        return hex(int(s, 16))
    except ValueError:
        return s


def parse_device_list(raw: Any) -> list[dict[str, str]]:
    """Parse `cfgutil --format JSON list` output into [{ecid, name, type}]."""
    devices: list[dict[str, str]] = []
    if not isinstance(raw, dict):
        return devices
    output = raw.get("Output")
    if isinstance(output, dict):
        for key, info in output.items():
            info = info if isinstance(info, dict) else {}
            devices.append({
                "ecid": str(key),
                "name": str(info.get("name") or ""),
                "type": str(info.get("deviceType") or ""),
            })
    if not devices:
        for ecid in raw.get("Devices") or []:
            devices.append({"ecid": str(ecid), "name": "", "type": ""})
    return devices


def _describe_devices(devices: list[dict[str, str]]) -> str:
    return ", ".join(
        f"{d['ecid']}" + (f" ({d['name'] or d['type']})" if (d["name"] or d["type"]) else "")
        for d in devices
    )


def select_target_ecid(devices: list[dict[str, str]], requested: str | None = None) -> str:
    """Pick exactly one target device; refuse to guess when several are attached."""
    if not devices:
        raise RuntimeError(
            "No iOS device found over USB. Connect your iPhone with a data cable, unlock it, "
            "tap Trust, and make sure Apple Configurator is quit (⌘Q)."
        )
    if requested:
        want = normalize_ecid(requested)
        for d in devices:
            if normalize_ecid(d["ecid"]) == want:
                return d["ecid"]
        raise RuntimeError(
            f"Device with ECID {requested} is not connected. Connected: {_describe_devices(devices)}"
        )
    if len(devices) > 1:
        raise RuntimeError(
            f"Multiple iOS devices are connected ({_describe_devices(devices)}). Disconnect the "
            "others or pass --ecid <ECID> so the layout is never written to the wrong device."
        )
    return devices[0]["ecid"]


def resolve_target_ecid(requested: str | None = None) -> str:
    """Query cfgutil for attached devices and return the single target ECID."""
    out = run_cfgutil(["--format", "JSON", "list"], expect_json=True)
    try:
        raw = json.loads(out) if out.strip() else {}
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Could not parse `cfgutil list` output: {out[:300]!r}") from exc
    return select_target_ecid(parse_device_list(raw), requested)


def ensure_paired(ecid: str) -> None:
    """Require `cfgutil get isPaired` to report exactly `yes` for the target device."""
    try:
        out = run_cfgutil(["get", "isPaired"], ecid=ecid)
    except RuntimeError as exc:
        raise RuntimeError(
            f"Could not confirm the iPhone is paired ({exc}). Unlock it, tap Trust, and retry."
        ) from exc
    tokens = out.strip().lower().split()
    if not tokens or tokens[-1] != "yes":
        raise RuntimeError(
            f"iPhone (ECID {ecid}) is not paired/trusted (isPaired: {out.strip()!r}). "
            "Unlock your iPhone, tap Trust, and retry."
        )


def prepare_device(args: argparse.Namespace) -> str:
    """GUI-closed check, single-device selection, and pairing check. Returns the target ECID."""
    ensure_configurator_gui_closed()
    ecid = resolve_target_ecid(getattr(args, "ecid", None))
    ensure_paired(ecid)
    print(f"Target device: ECID {ecid}")
    return ecid


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def clean_text(text: str, max_len: int = 1000) -> str:
    """Normalize whitespace and truncate cleanly at a word boundary."""
    normalized = " ".join((text or "").split())
    if len(normalized) <= max_len:
        return normalized
    cut = normalized[:max_len].rsplit(" ", 1)[0]
    return (cut or normalized[:max_len]).rstrip(".,;:- ") + "…"


def is_lookup_bundle_id(item: Any) -> bool:
    """Return True if an icon identifier is a valid app bundle ID candidate."""
    return (
        isinstance(item, str)
        and "." in item
        and not item.startswith(("/", "http://", "https://"))
    )


def _fetch_itunes_batch(
    bundle_ids: list[str],
    country: str,
) -> tuple[dict[str, dict[str, Any]], bool]:
    """
    Query Apple's public iTunes Lookup API for a batch of bundle IDs.
    Returns (found_map, request_succeeded).
    """
    if not bundle_ids:
        return {}, True

    req_by_lower = {bid.lower(): bid for bid in bundle_ids}
    qs = urllib.parse.urlencode(
        {"bundleId": ",".join(bundle_ids), "country": country},
        safe=",",
    )
    url = f"https://itunes.apple.com/lookup?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "iphone-app-organizer/1.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(
            f"[warn] App Store lookup failed for storefront '{country}' ({exc}); "
            "continuing with cached/local metadata.",
            file=sys.stderr,
        )
        return {}, False

    found: dict[str, dict[str, Any]] = {}
    for entry in payload.get("results", []):
        if not isinstance(entry, dict):
            continue
        raw_bid = entry.get("bundleId")
        if not isinstance(raw_bid, str):
            continue
        canonical_bid = req_by_lower.get(raw_bid.lower(), raw_bid)
        genres = [g for g in entry.get("genres", []) if isinstance(g, str)]
        primary_genre = entry.get("primaryGenreName") or (genres[0] if genres else "")
        found[canonical_bid] = {
            "trackName": str(entry.get("trackName") or "").strip(),
            "primaryGenreName": str(primary_genre).strip(),
            "genres": genres,
            "sellerName": str(entry.get("sellerName") or entry.get("artistName") or "").strip(),
            "description": clean_text(str(entry.get("description") or ""), max_len=1000),
            "country": country,
        }
    return found, True


def fetch_appstore_metadata(
    bundle_ids: Iterable[str],
    workdir: Path,
    country: str = "us",
    offline: bool = False,
    refresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """
    Fetch and cache iOS App Store metadata (trackName, genres, description)
    for bundle IDs via Apple's public iTunes Lookup API.
    """
    cache_path = workdir / "appstore_cache.json"
    cache: dict[str, dict[str, Any]] = {}
    if not refresh and cache_path.exists():
        try:
            loaded = load_json(cache_path)
            if isinstance(loaded, dict):
                cache = loaded
        except (OSError, json.JSONDecodeError):
            cache = {}

    unique_bids = sorted({b for b in bundle_ids if is_lookup_bundle_id(b)})
    missing = [b for b in unique_bids if b not in cache]

    if missing and not offline:
        primary_country = (country or os.environ.get("APPSTORE_COUNTRY") or "us").strip().lower()
        unresolved = list(missing)
        all_requests_ok = True
        cache_dirty = False

        # 1. Primary storefront lookup
        still_missing: list[str] = []
        for i in range(0, len(unresolved), ITUNES_BATCH_SIZE):
            batch = unresolved[i : i + ITUNES_BATCH_SIZE]
            found, ok = _fetch_itunes_batch(batch, primary_country)
            all_requests_ok = all_requests_ok and ok
            for bid in batch:
                if bid in found:
                    cache[bid] = found[bid]
                    cache_dirty = True
                else:
                    still_missing.append(bid)

        # 2. Fallback storefronts for region-specific apps (skip core Apple system apps)
        regional_candidates = [
            b for b in still_missing if not b.startswith("com.apple.")
        ]
        if regional_candidates and all_requests_ok:
            for fb_country in FALLBACK_STOREFRONTS:
                if fb_country == primary_country or not regional_candidates:
                    continue
                next_candidates: list[str] = []
                for i in range(0, len(regional_candidates), ITUNES_BATCH_SIZE):
                    batch = regional_candidates[i : i + ITUNES_BATCH_SIZE]
                    found, ok = _fetch_itunes_batch(batch, fb_country)
                    all_requests_ok = all_requests_ok and ok
                    for bid in batch:
                        if bid in found:
                            cache[bid] = found[bid]
                            cache_dirty = True
                        else:
                            next_candidates.append(bid)
                regional_candidates = next_candidates

        # 3. Record negative cache hits only when network requests succeeded
        if all_requests_ok:
            for bid in missing:
                if bid not in cache:
                    cache[bid] = {"not_found": True}
                    cache_dirty = True

        if cache_dirty:
            save_json(cache_path, cache)

    return {
        bid: meta
        for bid, meta in cache.items()
        if isinstance(meta, dict) and not meta.get("not_found")
    }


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


def build_app_profile(
    bid: str,
    app_map: dict[str, dict[str, str]],
    store_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Combine local device metadata, App Store metadata, and Apple built-in fallbacks."""
    local = app_map.get(bid, {})
    store = (store_map or {}).get(bid, {})
    builtin = APPLE_BUILTIN_METADATA.get(bid)

    disp = local.get("displayName") or (builtin[0] if builtin else "") or store.get("trackName") or bid
    itunes_name = local.get("itunesName") or ""
    track_name = store.get("trackName") or itunes_name or (builtin[0] if builtin else "")
    primary_genre = store.get("primaryGenreName") or (builtin[1] if builtin else "")
    genres = list(store.get("genres") or ([primary_genre] if primary_genre else []))
    if primary_genre and primary_genre not in genres:
        genres.insert(0, primary_genre)
    raw_desc = store.get("description") or (builtin[2] if builtin else "")

    return {
        "bundleIdentifier": bid,
        "displayName": disp,
        "itunesName": itunes_name,
        "appStoreName": track_name,
        "primaryGenre": primary_genre,
        "genres": genres,
        "sellerName": store.get("sellerName") or "",
        "description": clean_text(raw_desc, max_len=360),
        "fullDescription": raw_desc,
    }


def app_label(
    bid: str,
    app_map: dict[str, dict[str, str]],
    store_map: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Human-readable label for a bundle ID."""
    info = app_map.get(bid)
    if info:
        disp = info["displayName"]
        it = info["itunesName"] or ((store_map or {}).get(bid, {}).get("trackName") or "")
        if it and it.lower() != disp.lower() and disp == bid:
            return it
        if it and it.lower() != disp.lower() and len(it) <= 42:
            return f"{disp} ({it})"
        return disp
    store_track = (store_map or {}).get(bid, {}).get("trackName")
    if store_track:
        return store_track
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


def validate_layout_shape(layout: Any) -> list[str]:
    """
    Structural check that a JSON document is a cfgutil Home Screen layout:
    [dock[str...], page[str | [folderName, str... | [str...]...]...], ...].
    Rejects other JSON files (e.g. installed_apps_*.json) before they reach the device.
    """
    if not isinstance(layout, list):
        return [
            f"Expected a JSON array of Home Screen pages but got {type(layout).__name__}. "
            "(Did you pick an installed_apps_*.json file instead of a layout_*.json backup?)"
        ]
    errors: list[str] = []
    if len(layout) < 2:
        errors.append("Layout must have at least 2 arrays (dock + >=1 Home Screen page).")
    for p_idx, page in enumerate(layout):
        where = "Dock" if p_idx == 0 else f"Page {p_idx}"
        if not isinstance(page, list):
            errors.append(f"{where} is not an array: {page!r:.80}")
            continue
        for item in page:
            if isinstance(item, str):
                continue
            if p_idx == 0:
                errors.append(f"Dock contains a non-app item: {item!r:.80}")
                continue
            if not isinstance(item, list):
                errors.append(f"{where} contains an unsupported item: {item!r:.80}")
                continue
            if len(item) < 2 or not isinstance(item[0], str):
                errors.append(f"Malformed folder on {where}: {item!r:.80}")
                continue
            for elem in item[1:]:
                if isinstance(elem, str):
                    continue
                if isinstance(elem, list) and all(isinstance(x, str) for x in elem):
                    continue
                errors.append(f"Folder {item[0]!r} on {where} contains an invalid entry: {elem!r:.80}")
                break
    return errors


def _normalize_for_compare(
    layout: list[list[Any]],
    ignore: set[str],
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Flatten a layout into (dock, ordered home-screen stream) ignoring sub-page splits."""
    dock = [x for x in layout[0] if not (isinstance(x, str) and x in ignore)]
    stream: list[tuple[Any, ...]] = []
    for page in layout[1:]:
        for item in page:
            if isinstance(item, list):
                name, fitems = flatten_folder(item)
                stream.append(("folder", name, tuple(i for i in fitems if i not in ignore)))
            elif not (isinstance(item, str) and item in ignore):
                stream.append(("app", item))
    return dock, stream


def compare_layouts(
    expected: list[list[Any]],
    actual: list[list[Any]],
    ignore: Iterable[str] = (),
) -> list[str]:
    """
    Compare the layout we asked for with the layout read back from the device.
    `ignore` lists identifiers to skip (e.g. App Library apps iOS surfaced on apply).
    Returns human-readable differences (empty list == match).
    """
    ignore_set = set(ignore)
    exp_dock, exp_stream = _normalize_for_compare(expected, ignore_set)
    act_dock, act_stream = _normalize_for_compare(actual, ignore_set)
    if exp_dock == act_dock and exp_stream == act_stream:
        return []

    diffs: list[str] = []
    if exp_dock != act_dock:
        diffs.append(f"Dock differs: expected {exp_dock}, got {act_dock}.")

    def folders(stream: list[tuple[Any, ...]]) -> dict[str, list[tuple[str, ...]]]:
        out: dict[str, list[tuple[str, ...]]] = defaultdict(list)
        for entry in stream:
            if entry[0] == "folder":
                out[entry[1]].append(entry[2])
        return out

    exp_f, act_f = folders(exp_stream), folders(act_stream)
    for name in sorted(set(exp_f) | set(act_f), key=str.lower):
        e, a = exp_f.get(name, []), act_f.get(name, [])
        if not a:
            diffs.append(f"Folder {name!r} is missing on the device.")
        elif not e:
            diffs.append(f"Unexpected folder {name!r} on the device.")
        elif e != a:
            e_items = Counter(i for group in e for i in group)
            a_items = Counter(i for group in a for i in group)
            missing, extra = sorted((e_items - a_items).elements()), sorted((a_items - e_items).elements())
            if missing or extra:
                diffs.append(f"Folder {name!r} contents differ (missing: {missing}, unexpected: {extra}).")
            else:
                diffs.append(f"Folder {name!r} has the right apps but in a different order.")

    exp_apps = [entry[1] for entry in exp_stream if entry[0] == "app"]
    act_apps = [entry[1] for entry in act_stream if entry[0] == "app"]
    if Counter(exp_apps) != Counter(act_apps):
        missing = sorted((Counter(exp_apps) - Counter(act_apps)).elements())
        extra = sorted((Counter(act_apps) - Counter(exp_apps)).elements())
        diffs.append(f"Loose Home Screen apps differ (missing: {missing}, unexpected: {extra}).")

    if not diffs:
        diffs.append("Same apps and folders, but the Home Screen item order differs.")
    return diffs


def validate_layout(original: list[list[Any]], proposed: list[list[Any]]) -> list[str]:
    """
    Validate strict invariants:
    - Zero lost apps and zero duplicates
    - Valid pagination (<= 24 items per page)
    - Dense page packing: only the last Home Screen page may have < 24 items
    - Valid multi-page folder nesting (<= 9 apps per folder sub-page)
    """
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

    num_home_pages = len(proposed) - 1
    has_any_home_items = any(len(p) > 0 for p in original[1:])
    for p_idx, page in enumerate(proposed[1:], start=1):
        if len(page) == 0 and (num_home_pages > 1 or has_any_home_items):
            errors.append(f"Home Screen Page {p_idx} is empty.")
        elif p_idx < num_home_pages and len(page) < MAX_ITEMS_PER_PAGE:
            errors.append(
                f"Home Screen Page {p_idx} has unfilled real estate "
                f"({len(page)}/{MAX_ITEMS_PER_PAGE} items); only the last Home Screen page "
                f"(Page {num_home_pages}) may have fewer than {MAX_ITEMS_PER_PAGE} items."
            )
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
    unmapped_apps: list[dict[str, Any]],
    existing_folders: dict[str, list[str]],
    seed_new_folders: list[str] | None = None,
    model: str | None = None,
    batch_size: int = 50,
    max_retries: int = 3,
) -> dict[str, str]:
    """
    Batched Gemini API classification using App Name + App Store Genres + App Store Description.
    Dynamically infers new folder names when no existing folder fits.
    """
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key or not unmapped_apps:
        return {}

    resolved_model = resolve_gemini_model(model)
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{resolved_model}:generateContent"
    )

    all_results: dict[str, str] = {}
    known_new_folders = list(seed_new_folders or [])
    batches = [
        unmapped_apps[i : i + batch_size]
        for i in range(0, len(unmapped_apps), batch_size)
    ]

    for b_idx, batch in enumerate(batches, start=1):
        new_folders_line = (
            f"Previously inferred/preferred new folders (reuse where appropriate): "
            f"{json.dumps(known_new_folders, ensure_ascii=False)}\n"
            if known_new_folders
            else ""
        )
        prompt = (
            "You are an expert iPhone Home Screen organizer.\n"
            "Use each loose iOS app's display name, App Store title, App Store genres, and "
            "App Store description to assign it to the best folder:\n"
            "1. EXISTING FOLDERS FIRST: Prefer assigning an app to one of the user's EXISTING folders "
            "whenever its actual purpose matches that folder's theme (infer each existing folder's theme "
            "from its name and sample apps, and preserve its exact spelling and casing).\n"
            "2. INFER NEW FOLDER NAMES FROM APP STORE METADATA: For apps that do not fit any existing "
            "folder, cluster related apps by what they do (based on their App Store title, genres, and "
            "description) and invent concise, natural new folder names (1-3 words, Title Case).\n"
            "3. AVOID SINGLE-APP FOLDERS: Group at least 2 related loose apps per newly inferred folder "
            "whenever possible, and reuse folder names consistently instead of creating near-synonyms. "
            "If an app has no close peer, assign it to a broader accurate folder.\n"
            "4. Return ONLY a valid JSON object mapping each bundleIdentifier -> folderName.\n\n"
            f"Existing folders (name -> sample apps): {json.dumps(existing_folders, ensure_ascii=False)}\n"
            f"{new_folders_line}"
            f"Loose apps to classify (with iOS App Store metadata): {json.dumps(batch, ensure_ascii=False)}\n"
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
                batch_result = {
                    k: str(v).strip()
                    for k, v in parsed.items()
                    if isinstance(k, str) and str(v).strip()
                }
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
                    "falling back to App Store metadata inference for this batch.",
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
                    f"[warn] Gemini batch {b_idx} skipped ({exc}); using App Store metadata inference.",
                    file=sys.stderr,
                )
                break

        all_results.update(batch_result)
        existing_lower = {k.lower() for k in existing_folders}
        known_lower = {k.lower() for k in known_new_folders}
        for folder in batch_result.values():
            if folder.lower() not in existing_lower and folder.lower() not in known_lower:
                known_new_folders.append(folder)
                known_lower.add(folder.lower())

    return all_results


_KEYWORD_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def _keyword_matches(keyword: str, text_lower: str) -> bool:
    """Match ASCII keywords on word boundaries and non-ASCII/CJK keywords by substring."""
    kw = keyword.strip().lower()
    if not kw:
        return False
    if not kw.isascii():
        return kw in text_lower
    pat = _KEYWORD_PATTERN_CACHE.get(kw)
    if pat is None:
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])")
        _KEYWORD_PATTERN_CACHE[kw] = pat
    return bool(pat.search(text_lower))


def _tokenize_meaningful(text: str) -> list[str]:
    """Extract informative lowercase word tokens for folder similarity scoring."""
    tokens = re.findall(r"[a-z]{3,}|[\u4e00-\u9fff]{2,}", (text or "").lower())
    return [t for t in tokens if t not in STOPWORDS]


def _resolve_to_existing_folder(
    candidate_folder: str,
    existing_folders: dict[str, Any],
) -> str | None:
    """Return the user's exact existing folder name if candidate matches case-insensitively or by close alias."""
    existing_by_lower = {name.lower().strip(): name for name in existing_folders}
    cand_lower = candidate_folder.lower().strip()
    if cand_lower in existing_by_lower:
        return existing_by_lower[cand_lower]

    for alias in EXISTING_FOLDER_SYNONYMS.get(candidate_folder, ()):
        alias_lower = alias.lower().strip()
        if alias_lower in existing_by_lower:
            return existing_by_lower[alias_lower]
    return None


def _build_existing_folder_models(
    existing_folders: dict[str, tuple[int, int, list[Any]]],
    app_map: dict[str, dict[str, str]],
    store_map: dict[str, dict[str, Any]],
) -> tuple[dict[str, Counter[str]], dict[str, str], dict[str, float]]:
    """
    Build TF-IDF token profiles and dominant App Store genres for the user's
    existing folders so loose apps can be matched against existing folders dynamically.
    """
    folder_term_counts: dict[str, Counter[str]] = {}
    folder_dominant_genre: dict[str, str] = {}
    doc_freq: Counter[str] = Counter()

    for fname, (_, _, node) in existing_folders.items():
        _, fitems = flatten_folder(node)
        counts: Counter[str] = Counter()
        genre_counts: Counter[str] = Counter()

        for tok in _tokenize_meaningful(fname):
            counts[tok] += 6

        for bid in fitems:
            prof = build_app_profile(bid, app_map, store_map)
            for tok in _tokenize_meaningful(f"{prof['displayName']} {prof['appStoreName']}"):
                counts[tok] += 2
            for tok in _tokenize_meaningful(prof["description"]):
                counts[tok] += 1
            if prof["primaryGenre"]:
                genre_counts[prof["primaryGenre"]] += 1

        folder_term_counts[fname] = counts
        for term in counts:
            doc_freq[term] += 1

        if genre_counts and fitems:
            top_genre, top_count = genre_counts.most_common(1)[0]
            if top_count >= 2 and (top_count / len(fitems)) >= 0.5:
                folder_dominant_genre[fname] = top_genre

    num_folders = max(len(existing_folders), 1)
    idf: dict[str, float] = {
        term: math.log((num_folders + 1) / (df + 0.5)) + 0.5
        for term, df in doc_freq.items()
    }
    return folder_term_counts, folder_dominant_genre, idf


def _match_existing_folder_by_similarity(
    profile: dict[str, Any],
    folder_term_counts: dict[str, Counter[str]],
    folder_dominant_genre: dict[str, str],
    idf: dict[str, float],
) -> str | None:
    """Score a loose app's App Store metadata against existing folder profiles."""
    if not folder_term_counts:
        return None

    app_terms: Counter[str] = Counter()
    for tok in _tokenize_meaningful(f"{profile['displayName']} {profile['appStoreName']}"):
        app_terms[tok] += 3
    for tok in _tokenize_meaningful(" ".join(profile["genres"])):
        app_terms[tok] += 2
    for tok in _tokenize_meaningful(profile["description"]):
        app_terms[tok] += 1

    if not app_terms:
        return None

    scores: list[tuple[float, str]] = []
    for fname, fcounts in folder_term_counts.items():
        if not fcounts:
            continue
        norm = math.sqrt(sum((cnt * idf.get(t, 1.0)) ** 2 for t, cnt in fcounts.items())) or 1.0
        dot = 0.0
        matched_distinct_terms = 0
        for term, a_weight in app_terms.items():
            if term in fcounts:
                matched_distinct_terms += 1
                w = idf.get(term, 1.0)
                dot += (a_weight * w) * (fcounts[term] * w)
        if matched_distinct_terms < 2:
            continue
        score = dot / norm
        if profile["primaryGenre"] and folder_dominant_genre.get(fname) == profile["primaryGenre"]:
            score *= 1.25
        scores.append((score, fname))

    if not scores:
        return None
    scores.sort(reverse=True)
    best_score, best_folder = scores[0]
    runner_up = scores[1][0] if len(scores) > 1 else 0.0
    if best_score >= 6.5 and best_score >= runner_up * 1.25:
        return best_folder
    return None


def _infer_topic_from_profile(profile: dict[str, Any]) -> tuple[str, str]:
    """
    Infer (candidate_folder_name, broader_genre_folder_name) from an app's
    displayName, App Store title, App Store genres, and App Store description.
    """
    title_text = f"{profile['displayName']} {profile['appStoreName']}".lower()
    genre_text = " ".join(profile["genres"]).lower()
    desc_text = (profile["fullDescription"] or profile["description"]).lower()

    primary_genre = profile["primaryGenre"]
    broader_folder = APPSTORE_GENRE_TO_FOLDER.get(primary_genre, primary_genre or "Utilities")

    best_topic: str | None = None
    best_fallback: str = broader_folder
    best_score = 0

    for folder_name, topic_fallback_genre, keywords in DESCRIPTION_TOPIC_PROFILES:
        score = 0
        for kw in keywords:
            if _keyword_matches(kw, title_text):
                score += 4
            elif _keyword_matches(kw, genre_text):
                score += 2
            elif _keyword_matches(kw, desc_text):
                score += 1
        if score > best_score:
            best_score = score
            best_topic = folder_name
            best_fallback = APPSTORE_GENRE_TO_FOLDER.get(topic_fallback_genre, topic_fallback_genre)

    if best_topic and best_score >= 2:
        return best_topic, (broader_folder if primary_genre else best_fallback)

    if primary_genre:
        return broader_folder, broader_folder

    return "Utilities", "Utilities"


def infer_folders_from_appstore(
    bids: list[str],
    existing_folders: dict[str, tuple[int, int, list[Any]]],
    app_map: dict[str, dict[str, str]],
    store_map: dict[str, dict[str, Any]],
    keyword_fallbacks: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """
    Infer folder assignments for unmapped loose apps using App Name + iOS App Store
    Description + App Store Genres, consolidating 1-app new folders cleanly.
    """
    if not bids:
        return {}

    custom_rules = keyword_fallbacks or []
    folder_terms, folder_genres, idf = _build_existing_folder_models(
        existing_folders, app_map, store_map
    )

    tentative: dict[str, str] = {}
    broader_by_bid: dict[str, str] = {}

    for bid in bids:
        profile = build_app_profile(bid, app_map, store_map)
        combined_text = (
            f"{profile['displayName']} {profile['appStoreName']} "
            f"{' '.join(profile['genres'])} {profile['description']} {bid}"
        ).lower()

        # 1. Optional user-supplied keyword_fallbacks override
        matched_custom: str | None = None
        for rule in custom_rules:
            for kw in rule.get("keywords", []):
                if _keyword_matches(kw, combined_text):
                    matched_custom = rule["folder"]
                    break
            if matched_custom:
                break
        if matched_custom:
            resolved = _resolve_to_existing_folder(matched_custom, existing_folders)
            tentative[bid] = resolved or matched_custom
            continue

        # 2. Infer topic & broader genre from App Name + App Store Description + Genres
        topic_folder, broader_folder = _infer_topic_from_profile(profile)
        broader_resolved = _resolve_to_existing_folder(broader_folder, existing_folders) or broader_folder
        broader_by_bid[bid] = broader_resolved

        # Check if inferred topic maps directly to one of the user's existing folders
        existing_match = _resolve_to_existing_folder(topic_folder, existing_folders)
        if existing_match:
            tentative[bid] = existing_match
            continue

        # 3. Check TF-IDF content similarity against the apps inside existing folders
        sim_match = _match_existing_folder_by_similarity(
            profile, folder_terms, folder_genres, idf
        )
        if sim_match:
            tentative[bid] = sim_match
            continue

        # 4. Check if broader App Store genre maps to an existing folder when topic is generic
        if topic_folder == broader_folder and broader_resolved in existing_folders:
            tentative[bid] = broader_resolved
            continue

        tentative[bid] = topic_folder

    # 5. Consolidate newly inferred folders that contain only 1 app into their broader
    #    App Store genre or umbrella folder (if that folder exists or already has other apps).
    new_folder_counts = Counter(
        folder for folder in tentative.values() if folder not in existing_folders
    )
    for bid, folder in list(tentative.items()):
        if folder in existing_folders or new_folder_counts[folder] > 1:
            continue
        candidates: list[str] = []
        broader = broader_by_bid.get(bid)
        if broader and broader != folder:
            candidates.append(broader)
        for umbrella in SINGLETON_UMBRELLA_FALLBACK.get(folder, ()):
            resolved_umbrella = _resolve_to_existing_folder(umbrella, existing_folders) or umbrella
            if resolved_umbrella != folder and resolved_umbrella not in candidates:
                candidates.append(resolved_umbrella)

        for target_umbrella in candidates:
            if target_umbrella in existing_folders or new_folder_counts[target_umbrella] >= 1:
                new_folder_counts[folder] -= 1
                tentative[bid] = target_umbrella
                if target_umbrella not in existing_folders:
                    new_folder_counts[target_umbrella] += 1
                break

    return tentative


def cmd_snapshot(args: argparse.Namespace) -> None:
    """Fetch and back up current iPhone layout & installed apps."""
    ecid = prepare_device(args)

    workdir = Path(args.workdir).expanduser().resolve()
    backups_dir = workdir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

    layout = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True, ecid=ecid))
    shape_errors = validate_layout_shape(layout)
    if shape_errors:
        raise RuntimeError(
            "cfgutil returned an unexpected Home Screen layout:\n- " + "\n- ".join(shape_errors)
        )
    installed_apps = json.loads(
        run_cfgutil(["--format", "JSON", "get", "installedApps"], expect_json=True, ecid=ecid)
    )

    layout_backup = backups_dir / f"layout_{ts}.json"
    apps_backup = backups_dir / f"installed_apps_{ts}.json"
    save_json(layout_backup, layout)
    save_json(apps_backup, installed_apps)
    save_json(workdir / "current_layout.json", layout)
    save_json(workdir / "installed_apps.json", installed_apps)
    save_json(workdir / "current_device.json", {"ecid": ecid, "snapshot_ts": ts})

    print(f"Snapshot complete ({len(layout) - 1} Home Screen pages, {len(collect_all_items(layout))} items).")
    print(f"Layout backup: {layout_backup}")
    print(f"Current layout: {workdir / 'current_layout.json'}")
    print(f"Installed apps: {workdir / 'installed_apps.json'}")


def cmd_inspect(args: argparse.Namespace) -> None:
    """Write a compact JSON summary of existing folders and loose apps (enriched with App Store metadata)."""
    workdir = Path(args.workdir).expanduser().resolve()
    layout = load_json(Path(args.layout) if args.layout else workdir / "current_layout.json")
    installed_raw = load_json(Path(args.apps) if args.apps else workdir / "installed_apps.json")
    app_map = parse_installed_apps(installed_raw)

    store_map = fetch_appstore_metadata(
        collect_all_items(layout),
        workdir=workdir,
        country=args.country,
        offline=args.no_appstore,
        refresh=args.refresh_appstore,
    )

    folders_summary: list[dict[str, Any]] = []
    loose_by_page: dict[str, list[dict[str, Any]]] = {}

    for p_idx, page in enumerate(layout[1:], start=1):
        p_loose: list[dict[str, Any]] = []
        for item in page:
            if isinstance(item, list):
                fname, fitems = flatten_folder(item)
                genres = Counter(
                    build_app_profile(b, app_map, store_map)["primaryGenre"]
                    for b in fitems
                )
                genres.pop("", None)
                folders_summary.append({
                    "name": fname,
                    "page": p_idx,
                    "count": len(fitems),
                    "top_genres": [g for g, _ in genres.most_common(3)],
                    "sample_apps": [app_label(b, app_map, store_map) for b in fitems[:12]],
                })
            else:
                prof = build_app_profile(item, app_map, store_map)
                entry: dict[str, Any] = {
                    "bundleIdentifier": item,
                    "displayName": prof["displayName"],
                    "itunesName": prof["itunesName"],
                }
                if prof["appStoreName"] and prof["appStoreName"] != prof["displayName"]:
                    entry["appStoreName"] = prof["appStoreName"]
                if prof["primaryGenre"]:
                    entry["primaryGenre"] = prof["primaryGenre"]
                if prof["genres"]:
                    entry["genres"] = prof["genres"]
                if prof["description"]:
                    entry["description"] = prof["description"]
                p_loose.append(entry)
        if p_loose:
            loose_by_page[str(p_idx)] = p_loose

    summary = {
        "stats": {
            "home_screen_pages": len(layout) - 1,
            "dock_count": len(layout[0]),
            "existing_folder_count": len(folders_summary),
            "loose_item_count": sum(len(v) for v in loose_by_page.values()),
            "total_items": len(collect_all_items(layout)),
            "appstore_enriched_count": len(store_map),
        },
        "dock": [{"bundleIdentifier": b, "label": app_label(b, app_map, store_map)} for b in layout[0]],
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
    store_map: dict[str, dict[str, Any]] | None = None,
    include_page1: bool = False,
    use_gemini: bool = False,
    gemini_model: str | None = None,
    reclassify: bool = False,
) -> tuple[list[list[Any]], str, dict[str, Any]]:
    """Compute the proposed layout and a markdown dry-run report."""
    resolved_store_map = store_map or {}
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
                    samples: list[str] = []
                    for b in fitems[:12]:
                        lbl = app_label(b, app_map, resolved_store_map)
                        genre = build_app_profile(b, app_map, resolved_store_map)["primaryGenre"]
                        samples.append(f"{lbl} [{genre}]" if genre else lbl)
                    existing_folder_samples[fname] = samples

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

    unmapped_payloads: list[dict[str, Any]] = []
    for _, bid in loose_candidates:
        if bid in assignments_map:
            continue
        prof = build_app_profile(bid, app_map, resolved_store_map)
        item_payload: dict[str, Any] = {
            "bundleIdentifier": bid,
            "name": app_label(bid, app_map, resolved_store_map),
        }
        if prof["appStoreName"] and prof["appStoreName"].lower() != prof["displayName"].lower():
            item_payload["appStoreName"] = prof["appStoreName"]
        if prof["genres"]:
            item_payload["genres"] = prof["genres"]
        if prof["description"]:
            item_payload["description"] = clean_text(prof["description"], max_len=320)
        unmapped_payloads.append(item_payload)

    if unmapped_payloads and use_gemini:
        assignments_map.update(
            classify_with_gemini(
                unmapped_payloads,
                existing_folder_samples,
                seed_new_folders=configured_new_folders,
                model=gemini_model,
            )
        )

    remaining_bids = [bid for _, bid in loose_candidates if bid not in assignments_map]
    if remaining_bids:
        assignments_map.update(
            infer_folders_from_appstore(
                remaining_bids,
                existing_folders=existing_folders,
                app_map=app_map,
                store_map=resolved_store_map,
                keyword_fallbacks=keyword_fallbacks,
            )
        )

    # Normalize case-insensitive matches against existing folder names so we never
    # create a duplicate folder like "AI Tools" when "AI tools" already exists.
    existing_by_lower = {name.lower().strip(): name for name in existing_folders}

    moves_to_existing: dict[str, list[tuple[int, str]]] = defaultdict(list)
    moves_to_new_by_lower: dict[str, str] = {}
    moves_to_new: dict[str, list[tuple[int, str]]] = defaultdict(list)

    for orig_page, bid in loose_candidates:
        raw_target = assignments_map[bid].strip() or "Utilities"
        matched_existing = existing_by_lower.get(raw_target.lower())
        if matched_existing:
            moves_to_existing[matched_existing].append((orig_page, bid))
        else:
            canonical_new = moves_to_new_by_lower.setdefault(raw_target.lower(), raw_target)
            moves_to_new[canonical_new].append((orig_page, bid))

    proposed: list[list[Any]] = [copy.deepcopy(layout[0])]

    ordered_new_names = [n for n in configured_new_folders if n in moves_to_new]
    inferred_remaining = sorted(
        (n for n in moves_to_new if n not in ordered_new_names),
        key=lambda n: (n.lower() == "other apps", -len(moves_to_new[n]), n.lower()),
    )
    ordered_new_names.extend(inferred_remaining)

    new_folder_nodes = [
        encode_folder(fname, [bid for _, bid in moves_to_new[fname]])
        for fname in ordered_new_names
    ]

    # Build a single ordered stream of Home Screen items and pack sequentially into
    # full 24-slot pages so ONLY the final Home Screen page can have unfilled slots.
    home_stream: list[Any] = []
    special_trailing_items: list[Any] = []

    for p_idx, page in enumerate(layout[1:], start=1):
        for i_idx, item in enumerate(page):
            if isinstance(item, list):
                fname, fitems = flatten_folder(item)
                added = [bid for _, bid in moves_to_existing.get(fname, [])]
                if added and (p_idx, i_idx) == (existing_folders[fname][0], existing_folders[fname][1]):
                    home_stream.append(encode_folder(fname, [*fitems, *added], original_folder=item))
                else:
                    home_stream.append(copy.deepcopy(item))
            else:
                is_untouched = (
                    p_idx in keep_pages
                    or item in keep_items
                    or not isinstance(item, str)
                    or item.startswith(("/", "http://", "https://"))
                )
                if is_untouched:
                    if p_idx in keep_pages:
                        home_stream.append(item)
                    else:
                        special_trailing_items.append(item)

    home_stream.extend(new_folder_nodes)
    home_stream.extend(special_trailing_items)

    packed_pages = (
        [
            home_stream[i : i + MAX_ITEMS_PER_PAGE]
            for i in range(0, len(home_stream), MAX_ITEMS_PER_PAGE)
        ]
        if home_stream
        else [[]]
    )
    proposed.extend(packed_pages)

    errors = validate_layout(layout, proposed)
    if errors:
        raise ValueError("Layout validation failed:\n- " + "\n- ".join(errors))

    proposed_folder_page: dict[str, int] = {}
    for p_idx, page in enumerate(proposed[1:], start=1):
        for item in page:
            if isinstance(item, list) and item[0] not in proposed_folder_page:
                proposed_folder_page[item[0]] = p_idx

    compacted_shifts: list[tuple[str, int, int]] = []
    for fname, (orig_p, _, _) in existing_folders.items():
        new_p = proposed_folder_page.get(fname, orig_p)
        if new_p != orig_p:
            compacted_shifts.append((fname, orig_p, new_p))

    orig_page_sizes = [len(p) for p in layout[1:]]
    prop_page_sizes = [len(p) for p in proposed[1:]]
    total_moved_existing = sum(len(v) for v in moves_to_existing.values())
    total_moved_new = sum(len(v) for v in moves_to_new.values())
    enriched_loose = sum(1 for _, bid in loose_candidates if bid in resolved_store_map)

    lines: list[str] = [
        "# iPhone Home Screen Reorganization — Dry-Run Preview",
        "",
        "## Summary",
        (
            f"- **Home Screen pages:** {len(orig_page_sizes)} → **{len(prop_page_sizes)}** "
            f"(slots per page: `{orig_page_sizes}` → **`{prop_page_sizes}`**)"
        ),
        f"- **Apps moved into existing folders:** **{total_moved_existing}** (across {len(moves_to_existing)} folders)",
        f"- **Newly inferred folders to create:** **{len(ordered_new_names)}** (containing **{total_moved_new}** apps)",
        f"- **Existing folders shifted forward to fill pages:** **{len(compacted_shifts)}**",
        f"- **App Store metadata enriched:** **{enriched_loose}/{len(loose_candidates)}** loose apps",
        f"- **Untouched items:** Dock ({len(layout[0])} apps) + {len(untouched_loose)} loose items",
        f"- **Integrity check:** PASSED ({len(collect_all_items(layout))} items in → {len(collect_all_items(proposed))} items out; only last page has < {MAX_ITEMS_PER_PAGE} slots)",
        "",
        "## 1. Apps Moving into Existing Folders",
        "",
    ]

    for fname in sorted(moves_to_existing.keys(), key=lambda s: s.lower()):
        items = moves_to_existing[fname]
        orig_p, _, orig_node = existing_folders[fname]
        new_p = proposed_folder_page.get(fname, orig_p)
        _, orig_fitems = flatten_folder(orig_node)
        page_label = f"Page {orig_p}" if new_p == orig_p else f"Page {orig_p} → Page {new_p}"
        lines.append(
            f"### `{fname}` ({page_label}: {len(orig_fitems)} → {len(orig_fitems) + len(items)} apps)"
        )
        for p_idx, bid in items:
            genre = build_app_profile(bid, app_map, resolved_store_map)["primaryGenre"]
            genre_tag = f" *[{genre}]*" if genre else ""
            lines.append(
                f"- **{app_label(bid, app_map, resolved_store_map)}** (`{bid}`){genre_tag} — from Page {p_idx}"
            )
        lines.append("")

    lines.extend(["## 2. Newly Inferred Folders", ""])
    for fname in ordered_new_names:
        items = moves_to_new[fname]
        target_p = proposed_folder_page.get(fname, len(prop_page_sizes))
        lines.append(f"### `{fname}` (Page {target_p}: {len(items)} apps)")
        for p_idx, bid in items:
            genre = build_app_profile(bid, app_map, resolved_store_map)["primaryGenre"]
            genre_tag = f" *[{genre}]*" if genre else ""
            lines.append(
                f"- **{app_label(bid, app_map, resolved_store_map)}** (`{bid}`){genre_tag} — from Page {p_idx}"
            )
        lines.append("")

    if compacted_shifts:
        lines.extend(["## 3. Page Compaction (Filling Earlier Pages to 24 Slots)", ""])
        for fname, orig_p, new_p in compacted_shifts:
            lines.append(f"- **`{fname}`** — Page {orig_p} → **Page {new_p}**")
        lines.append("")

    untouched_section_num = 4 if compacted_shifts else 3
    lines.extend([
        f"## {untouched_section_num}. Left Untouched",
        f"- **Dock:** {', '.join(app_label(b, app_map, resolved_store_map) for b in layout[0])}",
        f"- **Page 1 loose apps ({sum(1 for p, _ in untouched_loose if p == 1)}):** "
        + ", ".join(app_label(b, app_map, resolved_store_map) for p, b in untouched_loose if p == 1),
    ])
    other_untouched = [(p, b) for p, b in untouched_loose if p != 1]
    if other_untouched:
        lines.append(
            "- **Other preserved items:** "
            + ", ".join(f"`{b}` (from Page {p})" for p, b in other_untouched)
        )

    stats = {
        "pages_before": len(orig_page_sizes),
        "pages_after": len(prop_page_sizes),
        "page_item_counts_before": orig_page_sizes,
        "page_item_counts_after": prop_page_sizes,
        "moved_existing": total_moved_existing,
        "existing_folders_touched": len(moves_to_existing),
        "new_folders_created": len(ordered_new_names),
        "moved_new": total_moved_new,
        "compacted_folders_shifted": len(compacted_shifts),
        "appstore_enriched_loose": enriched_loose,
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

    store_map = fetch_appstore_metadata(
        collect_all_items(layout),
        workdir=workdir,
        country=args.country,
        offline=args.no_appstore,
        refresh=args.refresh_appstore,
    )

    proposed, report, stats = build_plan(
        layout=layout,
        app_map=app_map,
        rules=rules,
        store_map=store_map,
        include_page1=args.include_page1,
        use_gemini=args.use_gemini,
        gemini_model=args.model,
        reclassify=args.reclassify,
    )

    out_layout = Path(args.output) if args.output else workdir / "proposed_layout.json"
    out_report = Path(args.report) if args.report else workdir / "dry_run_report.md"
    save_json(out_layout, proposed)
    out_report.write_text(report, encoding="utf-8")

    # Record which device this plan was computed for so `apply` can refuse to push it
    # to a different iPhone/iPad. Only known when planning from the workdir snapshot.
    planned_ecid: str | None = None
    device_path = workdir / "current_device.json"
    if layout_path.resolve() == (workdir / "current_layout.json").resolve() and device_path.exists():
        try:
            planned_ecid = (load_json(device_path) or {}).get("ecid")
        except (OSError, json.JSONDecodeError, AttributeError):
            planned_ecid = None
    save_json(
        plan_meta_path(out_layout),
        {
            "ecid": planned_ecid,
            "source_layout": str(layout_path),
            "created": dt.datetime.now().isoformat(timespec="seconds"),
        },
    )

    print("Dry-run plan generated (NO changes made to your iPhone).")
    print(json.dumps(stats, indent=2))
    print(f"Proposed layout: {out_layout}")
    print(f"Dry-run report:  {out_report}")


def plan_meta_path(layout_path: Path) -> Path:
    """Sidecar metadata path for a proposed layout (proposed_layout.json -> proposed_layout.meta.json)."""
    return layout_path.with_suffix(".meta.json")


def cmd_apply(args: argparse.Namespace) -> None:
    """Take pre-apply backup, validate invariants, apply layout, and verify live state."""
    if getattr(args, "force", False):
        raise RuntimeError(
            "`--force` has been split into two explicit flags: `--cfgutil-force` (pass --force to "
            "cfgutil set-icon-layout) and `--skip-validation` (bypass the zero-loss safety check; "
            "rarely appropriate). Re-run with the one you actually need."
        )
    workdir = Path(args.workdir).expanduser().resolve()
    proposed_path = (Path(args.layout) if args.layout else workdir / "proposed_layout.json").expanduser().resolve()
    if not proposed_path.exists():
        raise FileNotFoundError(f"Proposed layout not found: {proposed_path}. Run `plan` first.")

    proposed = load_json(proposed_path)
    shape_errors = validate_layout_shape(proposed)
    if shape_errors:
        raise RuntimeError(
            f"{proposed_path.name} is not a valid Home Screen layout:\n- " + "\n- ".join(shape_errors)
        )

    ecid = prepare_device(args)
    meta_path = plan_meta_path(proposed_path)
    if meta_path.exists():
        planned_ecid = (load_json(meta_path) or {}).get("ecid")
        if planned_ecid and normalize_ecid(planned_ecid) != normalize_ecid(ecid):
            raise RuntimeError(
                f"{proposed_path.name} was planned for device ECID {planned_ecid}, but the connected "
                f"device is ECID {ecid}. Re-run `plan --live` for this device."
            )

    live_before = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True, ecid=ecid))

    backups_dir = workdir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    pre_apply_backup = backups_dir / f"pre_apply_layout_{ts}.json"
    save_json(pre_apply_backup, live_before)
    print(f"Saved pre-apply safety backup: {pre_apply_backup}")

    errors = validate_layout(live_before, proposed)
    if errors:
        if not args.skip_validation:
            raise RuntimeError(
                "Safety check failed against live iPhone layout:\n- "
                + "\n- ".join(errors)
                + "\nRe-run `plan --live` to regenerate against the latest device state."
            )
        print(
            "WARNING: --skip-validation is set; applying despite these safety-check failures:\n- "
            + "\n- ".join(errors),
            file=sys.stderr,
        )

    if not args.yes:
        ans = input(f"Apply {proposed_path.name} to your connected iPhone? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted — no changes were applied.")
            return

    cfg_args = ["set-icon-layout"]
    if args.cfgutil_force:
        cfg_args.append("--force")
    cfg_args.append(str(proposed_path))
    run_cfgutil(cfg_args, ecid=ecid)

    # Post-apply live verification: read the device back and diff it against the plan
    # (ignoring App Library apps that iOS surfaces onto the Home Screen on apply).
    live_after = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True, ecid=ecid))
    after_shape_errors = validate_layout_shape(live_after)
    if after_shape_errors:
        differences = ["Could not read back a valid layout from the device:", *after_shape_errors]
        surfaced: list[str] = []
    else:
        before_ids = set(collect_all_items(live_before))
        after_ids = set(collect_all_items(live_after))
        surfaced = sorted(after_ids - before_ids)
        differences = compare_layouts(proposed, live_after, ignore=surfaced)

    undo_cmd = (
        f"uv run {Path(__file__)} restore --backup {pre_apply_backup} "
        f"--workdir {workdir} --ecid {ecid}"
    )
    verification = {
        "ecid": ecid,
        "matches_proposed": not differences,
        "differences": differences[:50],
        "pages_after": len(live_after) - 1 if isinstance(live_after, list) else None,
        "dock_count": len(live_after[0]) if not after_shape_errors else None,
        "total_items_after": len(collect_all_items(live_after)) if not after_shape_errors else None,
        "surfaced_app_library_items": surfaced,
        "pre_apply_backup": str(pre_apply_backup),
    }
    verify_path = Path(args.output) if args.output else workdir / "last_apply_verification.json"
    save_json(verify_path, verification)
    print(json.dumps(verification, indent=2, ensure_ascii=False))
    print(f"Verification written to: {verify_path}")
    print(f"Undo command: {undo_cmd}")

    if differences:
        raise RuntimeError(
            "Layout was sent to the device, but the live Home Screen does NOT match the proposed "
            f"layout ({len(differences)} difference(s); see {verify_path}). "
            "Review the device and use the undo command above if needed."
        )
    print("Done! iPhone Home Screen updated and verified against the proposed layout.")


def cmd_restore(args: argparse.Namespace) -> None:
    """Validate a saved layout backup, back up the current layout, then restore the backup."""
    backup_path = Path(args.backup).expanduser().resolve()
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")
    try:
        backup = load_json(backup_path)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Backup file is not valid JSON: {backup_path} ({exc})") from exc
    shape_errors = validate_layout_shape(backup)
    if shape_errors:
        raise RuntimeError(
            f"Refusing to restore {backup_path.name}: it is not a valid Home Screen layout.\n- "
            + "\n- ".join(shape_errors)
        )

    ecid = prepare_device(args)
    workdir = Path(args.workdir).expanduser().resolve()
    backups_dir = workdir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

    live_before = json.loads(run_cfgutil(["get-icon-layout"], expect_json=True, ecid=ecid))
    pre_restore_backup = backups_dir / f"pre_restore_layout_{ts}.json"
    save_json(pre_restore_backup, live_before)
    print(f"Saved pre-restore safety backup: {pre_restore_backup}")

    if not validate_layout_shape(live_before):
        not_in_backup = sorted(set(collect_all_items(live_before)) - set(collect_all_items(backup)))
        if not_in_backup:
            print(
                f"Note: {len(not_in_backup)} item(s) currently on the Home Screen are not in this "
                "backup and will be moved to the App Library (not deleted): "
                + ", ".join(not_in_backup[:20])
                + (" …" if len(not_in_backup) > 20 else "")
            )

    if not args.yes:
        ans = input(f"Restore {backup_path.name} to device ECID {ecid}? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted — no changes were applied.")
            return

    run_cfgutil(["set-icon-layout", str(backup_path)], ecid=ecid)
    print(f"Restored Home Screen layout from: {backup_path}")
    print(
        f"Undo command: uv run {Path(__file__)} restore --backup {pre_restore_backup} "
        f"--workdir {workdir} --ecid {ecid}"
    )


def _add_appstore_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--country",
        default="us",
        help="Primary App Store country code for metadata lookup (default: us, with multi-region fallback).",
    )
    parser.add_argument(
        "--no-appstore",
        action="store_true",
        help="Skip online iOS App Store metadata lookup and use only cached/local data.",
    )
    parser.add_argument(
        "--refresh-appstore",
        action="store_true",
        help="Re-fetch App Store metadata instead of using <workdir>/appstore_cache.json.",
    )


def _add_ecid_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ecid",
        default=None,
        help="Target device ECID (from `cfgutil list`). Required when more than one device is connected.",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="iPhone Home Screen folder organizer via Apple Configurator cfgutil."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snapshot", help="Fetch and back up current iPhone layout & installed apps.")
    p_snap.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory for backups & state.")
    _add_ecid_arg(p_snap)
    p_snap.set_defaults(func=cmd_snapshot)

    p_insp = sub.add_parser("inspect", help="Export compact JSON of existing folders & loose apps (with App Store metadata).")
    p_insp.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_insp.add_argument("--layout", default=None, help="Override input layout JSON path.")
    p_insp.add_argument("--apps", default=None, help="Override installed apps JSON path.")
    p_insp.add_argument("--output", default=None, help="Output inspection summary JSON path.")
    _add_appstore_args(p_insp)
    p_insp.set_defaults(func=cmd_inspect)

    p_plan = sub.add_parser("plan", help="Generate dry-run preview report and proposed_layout.json.")
    p_plan.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_plan.add_argument("--live", action="store_true", help="Snapshot live iPhone before planning.")
    _add_ecid_arg(p_plan)
    p_plan.add_argument("--layout", default=None, help="Override input layout JSON path.")
    p_plan.add_argument("--apps", default=None, help="Override installed apps JSON path.")
    p_plan.add_argument("--rules", default=None, help="Categorization rules JSON path.")
    p_plan.add_argument("--output", default=None, help="Output proposed layout JSON path.")
    p_plan.add_argument("--report", default=None, help="Output dry-run markdown report path.")
    p_plan.add_argument("--include-page1", action="store_true", help="Also organize loose apps on Page 1.")
    p_plan.add_argument(
        "--use-gemini",
        action="store_true",
        help="Use Gemini API (requires GEMINI_API_KEY) to infer folders from App Store metadata.",
    )
    p_plan.add_argument(
        "--model",
        default=None,
        help="Gemini model ID override (defaults to GEMINI_MODEL env var, or gemini-4-neon).",
    )
    p_plan.add_argument(
        "--reclassify",
        action="store_true",
        help="Ignore static assignments in rules and reclassify all loose apps fresh.",
    )
    _add_appstore_args(p_plan)
    p_plan.set_defaults(func=cmd_plan)

    p_apply = sub.add_parser("apply", help="Back up, validate, apply layout, and verify live iPhone.")
    p_apply.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory.")
    p_apply.add_argument("--layout", default=None, help="Proposed layout JSON to apply.")
    p_apply.add_argument("--output", default=None, help="Output verification JSON path.")
    p_apply.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt.")
    p_apply.add_argument(
        "--cfgutil-force",
        action="store_true",
        help="Pass --force to cfgutil set-icon-layout (does NOT skip the zero-loss safety check).",
    )
    p_apply.add_argument(
        "--skip-validation",
        action="store_true",
        help="DANGEROUS: apply even if the plan fails the zero-loss / pagination check against the live device.",
    )
    p_apply.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    _add_ecid_arg(p_apply)
    p_apply.set_defaults(func=cmd_apply)

    p_restore = sub.add_parser("restore", help="Validate, back up current layout, and restore a saved layout backup.")
    p_restore.add_argument("--backup", required=True, help="Path to a backup layout JSON file (layout_*.json).")
    p_restore.add_argument("--workdir", default=str(DEFAULT_WORKDIR), help="Working directory (pre-restore backup goes in <workdir>/backups).")
    p_restore.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt.")
    _add_ecid_arg(p_restore)
    p_restore.set_defaults(func=cmd_restore)

    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
