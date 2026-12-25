"""The bot's commands are listed in several files. These tests fail if the lists disagree."""
import json
import re
from pathlib import Path

import telegram_commands as tc

ROOT = Path(__file__).resolve().parent.parent
WORKER = (ROOT / "worker" / "worker.js").read_text(encoding="utf-8")
HIDDEN = {"/start"}  # Telegram sends it by itself, so it isn't shown to users
SHOWN = tc.KNOWN - HIDDEN


def slash_words(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w/<.])/[a-z]+\b", text))


def test_worker_accepts_the_same_commands():
    block = re.search(r"const COMMANDS = new Set\(\[(.*?)\]\)", WORKER, re.S).group(1)
    assert set(re.findall(r'"(/\w+)"', block)) == tc.KNOWN


def test_worker_menu_lists_every_command():
    assert {f"/{c}" for c in re.findall(r'\{ command: "(\w+)"', WORKER)} == SHOWN


def test_both_help_texts_match():
    block = re.search(r"const HELP =(.*?);\n", WORKER, re.S).group(1)
    worker_help = "".join(json.loads(s) for s in re.findall(r'"(?:[^"\\]|\\.)*"', block))
    assert worker_help == tc.HELP
    assert slash_words(tc.HELP) == SHOWN - {"/help"}


def test_docstring_and_readme_list_every_command():
    doc = tc.__doc__.split("Commands:")[1].split("Only chats")[0]
    assert slash_words(doc) == SHOWN
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    table = readme.split("## Telegram bot")[1].split("Only chats")[0]
    assert set(re.findall(r"`(/\w+)`", table)) == SHOWN


def test_commands_point_at_real_briefs_and_sections():
    config = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    ids = {e["id"] for e in config["editions"]}
    titles = [s["title"] for e in config["editions"] for s in e["sections"]]
    assert set(tc.EDITION_FOR.values()) <= ids
    for start in tc.SECTION_FOR.values():
        assert any(t.startswith(start) for t in titles), start
