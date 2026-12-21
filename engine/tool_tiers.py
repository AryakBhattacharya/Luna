"""
Risk tier classification for Luna's tools:
- Tier 1 (Auto-run): Read-only / safe queries & non-destructive local helpers.
- Tier 2 (Scoped / Confirm): Local file writes/organization, command execution, reversible Workspace writes.
- Tier 3 (Explicit Approval Required): External or irreversible actions (sending emails, deleting files/events, power actions).
"""

TIER_1 = 1
TIER_2 = 2
TIER_3 = 3

TOOL_TIER_MAP = {
    # Tier 1: Safe / read-only / non-destructive
    "daily_briefing": TIER_1,
    "get_system_info": TIER_1,
    "web_search": TIER_1,
    "web_fetch": TIER_1,
    "analyze_data": TIER_1,
    "file_search": TIER_1,
    "file_read": TIER_1,
    "file_list": TIER_1,
    "grep_search": TIER_1,
    "analyze_screen": TIER_1,
    "take_screenshot": TIER_1,
    "set_timer": TIER_1,
    "schedule_reminder": TIER_1,
    "remember_fact": TIER_1,
    "knowledge_search": TIER_1,
    "media_control": TIER_1,
    "system_volume": TIER_1,
    "system_brightness": TIER_1,
    "calendar_list_events": TIER_1,
    "drive_search_files": TIER_1,
    "drive_download_file": TIER_1,
    "gmail_list_emails": TIER_1,
    "tasks_list": TIER_1,
    "download_media": TIER_1,
    # Tier 2: Scoped local edits, shell commands, reversible workspace writes
    "file_write": TIER_2,
    "file_edit": TIER_2,
    "file_organize": TIER_2,
    "run_shell": TIER_2,
    "system_toggle": TIER_2,
    "calendar_create_event": TIER_2,
    "calendar_update_event": TIER_2,
    "drive_upload_file": TIER_2,
    "gmail_create_draft": TIER_2,
    "tasks_add": TIER_2,
    "tasks_update": TIER_2,
    "tasks_complete": TIER_2,
    # Tier 3: External or irreversible actions
    "gmail_send_email": TIER_3,
    "file_delete": TIER_3,
    "calendar_delete_event": TIER_3,
    "system_power": TIER_3,
}


def get_tool_tier(tool_name: str, args: dict = None) -> int:
    args = args or {}
    if tool_name == "clipboard":
        return TIER_2 if args.get("action") == "write" else TIER_1
    if tool_name == "window_control":
        return TIER_2 if args.get("action") == "close" else TIER_1
    if tool_name == "app_control":
        return TIER_2 if args.get("action") == "close" else TIER_1
    return TOOL_TIER_MAP.get(tool_name, TIER_2)


def requires_approval(tool_name: str, args: dict = None) -> bool:
    return get_tool_tier(tool_name, args) >= TIER_2


def describe_tool_action(tool_name: str, args: dict = None) -> str:
    args = args or {}
    tier = get_tool_tier(tool_name, args)
    tier_label = {
        TIER_1: "Tier 1 (Auto)",
        TIER_2: "Tier 2 (Confirm)",
        TIER_3: "Tier 3 (Explicit Approval)",
    }[tier]

    if tool_name == "gmail_send_email":
        detail = f"Send email to '{args.get('to', '')}' with subject '{args.get('subject', '')}'"
    elif tool_name == "gmail_create_draft":
        detail = f"Create Gmail draft for '{args.get('to', '')}' with subject '{args.get('subject', '')}'"
    elif tool_name in ("file_write", "file_edit"):
        detail = f"{'Edit' if tool_name == 'file_edit' else 'Write to'} file '{args.get('path', '')}'"
    elif tool_name == "file_delete":
        detail = f"Permanently delete file '{args.get('path', '')}'"
    elif tool_name == "file_organize":
        detail = f"Organize files in '{args.get('directory', '')}'"
    elif tool_name == "run_shell":
        detail = f"Run command `{args.get('command', '')}` in '{args.get('working_dir', '.')}'"
    elif tool_name == "system_power":
        detail = f"Execute PC power action: {args.get('action', '')}"
    elif tool_name == "calendar_delete_event":
        detail = f"Delete Calendar event matching '{args.get('query', '')}'"
    elif tool_name in ("calendar_create_event", "calendar_update_event"):
        detail = f"{tool_name.replace('_', ' ')}: {args.get('title') or args.get('query', '')}"
    else:
        arg_preview = ", ".join(f"{k}={repr(v)[:40]}" for k, v in args.items())
        detail = f"{tool_name}({arg_preview})"

    return f"[{tier_label}] {detail}"
