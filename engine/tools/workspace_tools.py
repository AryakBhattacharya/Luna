import fnmatch
import os
import shutil
import subprocess


_BLOCKED_PREFIXES = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
)

_BLOCKED_CMD_PATTERNS = (
    "format ",
    "rm -rf /",
    "del /s /q c:\\",
    "rmdir /s /q c:\\",
    "shutdown ",
    "restart-computer",
)

_EXT_CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".csv", ".xlsx", ".pptx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Code": {".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".yaml", ".yml"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg"},
    "Video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
}


_ACTIVE_WORKSPACE = ""


def set_active_workspace(path: str):
    global _ACTIVE_WORKSPACE
    if path and path.strip():
        _ACTIVE_WORKSPACE = os.path.abspath(os.path.expanduser(path.strip()))
    else:
        _ACTIVE_WORKSPACE = ""


def get_active_workspace() -> str:
    return _ACTIVE_WORKSPACE


def resolve_scoped_path(path: str, base_dir: str = None) -> str:
    """Resolve a user-supplied path safely, blocking protected OS directories."""
    raw = (path or ".").strip()
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        root = os.path.abspath(base_dir or _ACTIVE_WORKSPACE or os.getcwd())
        resolved = os.path.abspath(os.path.join(root, expanded))
    else:
        resolved = os.path.abspath(expanded)

    lower = resolved.lower()
    for prefix in _BLOCKED_PREFIXES:
        if lower == prefix or lower.startswith(prefix + os.sep):
            raise PermissionError(f"Access to protected system path '{resolved}' is blocked.")
    return resolved


class WorkspaceTools:
    """Scoped file/folder operations and timeout-bounded shell execution."""

    @staticmethod
    def file_read(path: str, max_chars: int = 8000) -> str:
        target = resolve_scoped_path(path)
        if not os.path.exists(target):
            return f"File not found: {target}"
        if os.path.isdir(target):
            return f"'{target}' is a directory. Use file_list instead."
        limit = max(200, min(int(max_chars or 8000), 32000))
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(limit + 1)
        truncated = len(content) > limit
        content = content[:limit]
        suffix = "\n...[truncated]" if truncated else ""
        return f"Contents of {target}:\n{content}{suffix}"

    @staticmethod
    def file_write(path: str, content: str, append: bool = False) -> str:
        target = resolve_scoped_path(path)
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(content or "")
        verb = "Appended to" if append else "Wrote"
        return f"{verb} {target} ({len(content or '')} chars)."

    @staticmethod
    def file_list(directory: str = ".", pattern: str = "*") -> str:
        target = resolve_scoped_path(directory)
        if not os.path.exists(target):
            return f"Directory not found: {target}"
        if not os.path.isdir(target):
            return f"'{target}' is not a directory."
        pat = (pattern or "*").strip() or "*"
        entries = []
        for name in sorted(os.listdir(target)):
            if fnmatch.fnmatch(name.lower(), pat.lower()):
                full = os.path.join(target, name)
                tag = "[DIR]" if os.path.isdir(full) else f"[{os.path.getsize(full)} B]"
                entries.append(f"- {name} {tag}")
            if len(entries) >= 80:
                entries.append("... (listing capped at 80 items)")
                break
        if not entries:
            return f"No items matching '{pat}' in {target}."
        return f"Directory {target}:\n" + "\n".join(entries)

    @staticmethod
    def file_organize(directory: str, dry_run: bool = False) -> str:
        target = resolve_scoped_path(directory)
        if not os.path.isdir(target):
            return f"Directory not found: {target}"
        moved = []
        for name in sorted(os.listdir(target)):
            full = os.path.join(target, name)
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(name)[1].lower()
            category = "Other"
            for cat, exts in _EXT_CATEGORIES.items():
                if ext in exts:
                    category = cat
                    break
            dest_dir = os.path.join(target, category)
            dest_path = os.path.join(dest_dir, name)
            if not dry_run:
                os.makedirs(dest_dir, exist_ok=True)
                shutil.move(full, dest_path)
            moved.append(f"{name} -> {category}/{name}")
        if not moved:
            return f"No files to organize in {target}."
        prefix = "[Dry Run] Would organize" if dry_run else "Organized"
        return f"{prefix} {len(moved)} file(s) in {target}:\n" + "\n".join(moved[:25])

    @staticmethod
    def file_delete(path: str) -> str:
        target = resolve_scoped_path(path)
        if not os.path.exists(target):
            return f"File not found: {target}"
        if os.path.isdir(target):
            return f"Refusing to delete directory '{target}' via file_delete."
        os.remove(target)
        return f"Deleted file: {target}"

    @staticmethod
    def run_shell(command: str, working_dir: str = ".", timeout_seconds: int = 15) -> str:
        cmd = (command or "").strip()
        if not cmd:
            return "No command provided."
        lower_cmd = cmd.lower()
        for blocked in _BLOCKED_CMD_PATTERNS:
            if blocked in lower_cmd:
                return f"Blocked unsafe command pattern: '{blocked.strip()}'."

        cwd = resolve_scoped_path(working_dir or ".")
        if not os.path.isdir(cwd):
            return f"Working directory not found: {cwd}"

        timeout = max(1, min(int(timeout_seconds or 15), 30))
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            parts = [f"Exit code: {proc.returncode} (cwd: {cwd})"]
            if out:
                parts.append("STDOUT:\n" + out[:3000])
            if err:
                parts.append("STDERR:\n" + err[:1500])
            return "\n".join(parts)
        except subprocess.TimeoutExpired:
            return f"Command timed out after {timeout}s: {cmd}"
        except Exception as e:
            return f"Command execution failed: {e}"
