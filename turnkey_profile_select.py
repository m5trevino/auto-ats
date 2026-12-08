"""Turn Key profile selection for Auto-ATS.

Only decides WHICH Turn Key profile JSON is loaded. It does not build or change
any model request.

Profile folder : <auto-ats>/turnkey-profiles/
Shared state   : <auto-ats>/.turnkey-profile   (one file name from that folder)
Override       : env AUTOATS_TURNKEY_PROFILE   (file name in the folder, or a path)

Resolution order (resolve_profile):
  1. AUTOATS_TURNKEY_PROFILE, if it names an existing file
  2. the state file, if it names an existing file
  3. the caller's own legacy default (unchanged behaviour)

CLI (used by launcher.sh):
  python3 turnkey_profile_select.py list            numbered list
  python3 turnkey_profile_select.py current         resolved selection
  python3 turnkey_profile_select.py select N|FILE   save a pick to the state file
  python3 turnkey_profile_select.py menu            interactive numbered menu
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
PROFILES_DIR = PROJECT_ROOT / "turnkey-profiles"
STATE_FILE = PROJECT_ROOT / ".turnkey-profile"
ENV_VAR = "AUTOATS_TURNKEY_PROFILE"


def _read_json(path: Path) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_turnkey_profile(data: Optional[dict]) -> bool:
    return isinstance(data, dict) and all(k in data for k in ("deck", "stages", "pipeline"))


def _providers(deck) -> list:
    out = []
    for card in deck if isinstance(deck, list) else []:
        p = card.get("provider") if isinstance(card, dict) else None
        if p and p not in out:
            out.append(p)
    return out


def list_profiles() -> list:
    """Profiles in turnkey-profiles/, sorted by file name."""
    items = []
    if not PROFILES_DIR.is_dir():
        return items
    for p in sorted(PROFILES_DIR.glob("*.json"), key=lambda x: x.name.lower()):
        data = _read_json(p)
        if not is_turnkey_profile(data):
            continue
        deck = data.get("deck") or []
        name = str(data.get("name") or "").strip() or p.stem
        items.append({
            "file": p.name,
            "path": str(p),
            "name": name,
            "deck_size": len(deck) if isinstance(deck, list) else 0,
            "providers": _providers(deck),
        })
    return items


def _locate(value: str) -> Optional[Path]:
    """Turn a file name (in the folder) or a path into an existing file."""
    value = (value or "").strip()
    if not value:
        return None
    cand = PROFILES_DIR / value
    if cand.is_file():
        return cand.resolve()
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p.resolve() if p.is_file() else None


def _read_state() -> str:
    try:
        return STATE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def resolve_profile(default: Optional[str] = None) -> Optional[str]:
    """Return the selected profile path, or `default` if nothing is selected."""
    for value in (os.environ.get(ENV_VAR, ""), _read_state()):
        found = _locate(value)
        if found:
            return str(found)
    return default


def selection_source() -> str:
    if _locate(os.environ.get(ENV_VAR, "")):
        return "env"
    if _locate(_read_state()):
        return "state"
    return "default"


def save_selection(choice: str) -> Path:
    """Save a pick (1-based number from list_profiles, file name, or path)."""
    choice = (choice or "").strip()
    target: Optional[Path] = None
    if choice.isdigit():
        items = list_profiles()
        idx = int(choice)
        if 1 <= idx <= len(items):
            target = Path(items[idx - 1]["path"])
    else:
        target = _locate(choice)
    if not target or not is_turnkey_profile(_read_json(target)):
        raise ValueError(f"Not a Turn Key profile: {choice!r}")
    try:
        stored = target.name if target.parent == PROFILES_DIR.resolve() else str(target)
    except OSError:
        stored = str(target)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(stored + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)
    return target


def _current_file() -> Optional[str]:
    cur = resolve_profile(None)
    return Path(cur).name if cur else None


def print_list() -> list:
    items = list_profiles()
    current = _current_file()
    print(f"Turn Key profiles in {PROFILES_DIR}")
    if not items:
        print("  (none)")
    width = max([len(i["file"]) for i in items] or [0])
    for n, i in enumerate(items, 1):
        mark = "*" if i["file"] == current else " "
        prov = ",".join(i["providers"])
        print(f" {mark}{n:2d}) {i['file']:<{width}}  {i['name']}  "
              f"[{i['deck_size']} model{'s' if i['deck_size'] != 1 else ''}{': ' + prov if prov else ''}]")
    return items


def print_current() -> None:
    cur = resolve_profile(None)
    src = selection_source()
    if cur:
        print(f"Selected Turn Key profile ({src}): {cur}")
    else:
        print("Selected Turn Key profile: none (each caller uses its own built-in default)")
    if os.environ.get(ENV_VAR) and src != "env":
        print(f"  note: {ENV_VAR} is set but does not point to a file")


def menu(stream=None) -> int:
    items = print_list()
    print_current()
    if not items:
        return 1
    prompt = f"Pick a profile [1-{len(items)}, Enter = keep current]: "
    if stream is None:
        stream = sys.stdin
    sys.stdout.write(prompt)
    sys.stdout.flush()
    line = stream.readline()
    if line == "":
        print()
        return 0
    choice = line.strip()
    if not choice:
        return 0
    try:
        target = save_selection(choice)
    except ValueError as e:
        print(f"[ERROR] {e}")
        return 1
    print(f"[OK] Turn Key profile set to {target.name}")
    if os.environ.get(ENV_VAR):
        print(f"  note: {ENV_VAR} is set in the environment and overrides the saved pick")
    return 0


def main(argv: list) -> int:
    cmd = argv[1] if len(argv) > 1 else "list"
    if cmd == "list":
        print_list()
        return 0
    if cmd == "current":
        print_current()
        return 0
    if cmd == "select":
        if len(argv) < 3:
            print("usage: turnkey_profile_select.py select N|FILE")
            return 2
        try:
            target = save_selection(argv[2])
        except ValueError as e:
            print(f"[ERROR] {e}")
            return 1
        print(f"[OK] Turn Key profile set to {target.name}")
        return 0
    if cmd == "menu":
        return menu()
    if cmd == "resolve":
        print(resolve_profile(argv[2] if len(argv) > 2 else "") or "")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
