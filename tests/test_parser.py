"""Keyword parser checks, including Joe wake words, organize, sleep, and play titles."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.core.parser import parse

# phrase, action, target
CASES = [
    ("play dar e nijat ep 30", "play_video", "dar e nijat ep 30"),
    ("play apna mujhe to laga song", "play_song", "apna mujhe to laga"),
    ("play shape of you", "play_song", "shape of you"),
    ("hey joe please play believers", "play_song", "believers"),
    ("joe play bohemian rhapsody", "play_song", "bohemian rhapsody"),
    ("dar e nijat episode 30", "play_video", "dar e nijat episode 30"),
    ("watch inception", "play_song", "inception"),
    ("dekho dar e nijat ep 30", "play_video", "dar e nijat ep 30"),
    ("shape of you bajao", "play_song", "shape of you"),
    ("youtube par dar e nijat ep 30", "play_video", "dar e nijat ep 30"),
    ("apna mujhe to laga do", "play_song", "apna mujhe to"),
    ("spotify chalao", "play_song", "spotify"),
    ("gana kesariya sunao", "play_song", "kesariya"),
    ("valorant kholo", "open_app", "valorant"),
    ("chrome open karo", "open_app", "chrome"),
    ("mera cv dhoondo", "find_files", "cv"),
    ("python tutorials dhoondo", "search_web", "python tutorials"),
    ("open notepad", "open_app", "notepad"),
    ("search best pizza", "search_web", "best pizza"),
    ("play song smells like teen spirit", "play_song", "smells like teen spirit"),
    ("open chrome for me please", "open_app", "chrome"),
    ("can you open spotify for me?", "open_app", "spotify"),
    ("can you just open spotify for me?", "open_app", "spotify"),
    ("hey joe could you please launch discord", "open_app", "discord"),
    ("would you play bohemian rhapsody for me", "play_song", "bohemian rhapsody"),
    ("organize my downloads", "organize_files", "downloads"),
    ("arrange my downloads", "organize_files", "downloads"),
    ("arrange files in desktop", "organize_files", "desktop"),
    ("downloads arrange karo", "organize_files", "downloads"),
    ("downloads organize karo", "organize_files", "downloads"),
    ("undo organize", "undo_organize", ""),
    ("open downloads", "open_folder", "downloads"),
    ("open folder docs", "open_folder", "docs"),
    ("take a screenshot", "take_screenshot", ""),
    ("take a screenshot named bug1", "take_screenshot", "bug1"),
    ("open terminal", "open_terminal", ""),
    ("open terminal in desktop", "open_terminal", "desktop"),
    ("open joe in vscode", "open_vscode", "joe"),
    ("system status", "system_status", ""),
    ("goodnight joe", "sleep", ""),
]


def main() -> int:
    failed = 0
    for phrase, action, target in CASES:
        command = parse(phrase)
        got = None if command is None else (command.action, command.argument)
        ok = got == (action, target)
        print(("PASS" if ok else "FAIL"), repr(phrase), "->", got)
        if not ok:
            print("      expected", (action, target))
            failed += 1
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
