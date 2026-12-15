"""Action registry for Joe."""

from __future__ import annotations

import logging

from joe.actions import (
    browser_agent,
    browser_open,
    clipboard_read,
    delete_file,
    dev_tools,
    draw_screen,
    file_ops,
    find_files,
    forensics,
    history_actions,
    media_control,
    metadata_ops,
    open_app,
    open_folder,
    organize_files,
    play_song,
    read_file,
    rename_file,
    screen_vision,
    search_web,
    system_control,
    system_specs,
    take_screenshot,
)
from joe.actions.base import ActionContext, ActionFn, ActionResult

log = logging.getLogger(__name__)

REGISTRY: dict[str, ActionFn] = {
    "open_app": open_app.run,
    "open_folder": open_folder.run,
    "take_screenshot": take_screenshot.run,
    "draw_screen": draw_screen.run,
    "look_at_screen": screen_vision.run_look,
    "lookout_watch": screen_vision.run_lookout,
    "read_clipboard": clipboard_read.run,
    "open_vscode": dev_tools.run_vscode,
    "open_terminal": dev_tools.run_terminal,
    "system_status": dev_tools.run_system_status,
    "system_control": system_control.run,
    "system_specs": system_specs.run,
    "storage_health": system_specs.run_storage_health,
    "temperatures": system_specs.run_temperatures,
    "read_metadata": metadata_ops.run_read,
    "delete_metadata": metadata_ops.run_delete,
    "forensic_inspect": forensics.run,
    "create_folder": file_ops.run_create_folder,
    "remove_background": file_ops.run_remove_background,
    "convert_file": file_ops.run_convert_file,
    "copy_text": file_ops.run_copy_text,
    "paste_text": file_ops.run_paste_text,
    "browser_automate": browser_agent.run,
    "play_song": play_song.run,
    "play_video": play_song.run,
    "media_control": media_control.run,
    "search_web": search_web.run,
    "browser_open": browser_open.run,
    "find_files": find_files.run,
    "read_file": read_file.run,
    "rename_file": rename_file.run,
    "delete_file": delete_file.run,
    "organize_files": organize_files.run,
    "undo_organize": organize_files.run_undo,
    "undo_action": history_actions.run_undo_action,
    "search_past_conversations": history_actions.run_search_history,
}

__all__ = ["REGISTRY", "ActionContext", "ActionResult", "available", "run_action"]


def available() -> list[str]:
    return sorted(REGISTRY)


def run_action(name: str, argument: str, ctx: ActionContext) -> ActionResult:
    """Run a registered action, turning any failure into a reportable result."""
    action = REGISTRY.get(name)
    if action is None:
        log.error("Unknown action %r", name)
        return ActionResult.failure(f"I don't know how to {name.replace('_', ' ')}")

    try:
        return action(argument, ctx)
    except Exception as exc:
        log.error("Action %s failed (%s)", name, type(exc).__name__)
        return ActionResult.failure("That didn't work, check logs/joe.log")
