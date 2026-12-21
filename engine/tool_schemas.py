TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "daily_briefing",
            "description": "Fetch a daily briefing combining current weather, upcoming Google Calendar events, unread Gmail emails, and pending Google Tasks.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_info",
            "description": "Get current PC status (CPU, RAM, battery) and approximate user location.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "media_control",
            "description": "Control media/music playback: play/pause, next track, previous track, or stop.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "play_pause",
                            "next",
                            "previous",
                            "stop"
                        ]
                    }
                },
                "required": [
                    "action"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "system_volume",
            "description": "Control PC audio volume: increase, decrease, mute/unmute, or set an exact percentage (0-100).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "up",
                            "down",
                            "mute",
                            "set"
                        ]
                    },
                    "level": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100
                    }
                },
                "required": [
                    "action"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "system_brightness",
            "description": "Set screen brightness percentage (0-100).",
            "parameters": {
                "type": "object",
                "properties": {
                    "level": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100
                    }
                },
                "required": [
                    "level"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "system_power",
            "description": "Perform a PC power action ONLY when the user explicitly commands to lock, sleep, shutdown, or restart the computer. NEVER call for greetings or goodbyes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "lock",
                            "sleep",
                            "shutdown",
                            "restart"
                        ]
                    }
                },
                "required": [
                    "action"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "system_toggle",
            "description": "Toggle or open settings for Wi-Fi, Bluetooth, or Airplane mode.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "enum": [
                            "wifi",
                            "bluetooth",
                            "airplane"
                        ]
                    },
                    "state": {
                        "type": "string",
                        "enum": [
                            "on",
                            "off",
                            "settings"
                        ]
                    }
                },
                "required": [
                    "target",
                    "state"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "app_control",
            "description": "Open, close, or focus an installed desktop application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "open",
                            "close",
                            "focus"
                        ]
                    },
                    "app_name": {
                        "type": "string"
                    }
                },
                "required": [
                    "action",
                    "app_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "window_control",
            "description": "List, focus, minimize, maximize, or close an open desktop window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "focus",
                            "minimize",
                            "maximize",
                            "close"
                        ]
                    },
                    "title": {
                        "type": "string"
                    }
                },
                "required": [
                    "action"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "Read from or write text to the Windows clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "read",
                            "write"
                        ]
                    },
                    "text": {
                        "type": "string"
                    }
                },
                "required": [
                    "action"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_screen",
            "description": "Capture the user's current desktop screen and answer a question about what is visible on it (e.g. errors, articles, UI).",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "What the user wants to know about the screen."
                    }
                },
                "required": [
                    "prompt"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Capture a screenshot of the desktop and save it to Pictures.",
            "parameters": {
                "type": "object",
                "properties": {
                    "save_path": {
                        "type": "string"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_search",
            "description": "Search local Desktop, Documents, Downloads, or a given directory for files matching a query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "directory": {
                        "type": "string"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Start a background countdown timer in seconds with an optional label.",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {
                        "type": "integer",
                        "minimum": 1
                    },
                    "label": {
                        "type": "string"
                    }
                },
                "required": [
                    "seconds"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search Google for live, recent, or verifiable factual information "
                "(current events, weather, prices, scores, releases, people, dates, statistics) "
                "and extract main information along with relevant image URLs when applicable."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_create_event",
            "description": "Create a Google Calendar event using an ISO 8601 start_time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string"
                    },
                    "start_time_iso": {
                        "type": "string",
                        "description": "Exact ISO 8601 datetime string"
                    },
                    "duration_minutes": {
                        "type": "integer"
                    }
                },
                "required": [
                    "title",
                    "start_time_iso"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_list_events",
            "description": "List upcoming Google Calendar events.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days_ahead": {
                        "type": "integer"
                    },
                    "max_results": {
                        "type": "integer"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_delete_event",
            "description": "Delete an upcoming Google Calendar event matching a search query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "drive_upload_file",
            "description": "Upload a local file to Google Drive.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string"
                    }
                },
                "required": [
                    "file_path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "drive_search_files",
            "description": "Search files in Google Drive by name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "max_results": {
                        "type": "integer"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "drive_download_file",
            "description": "Download a file from Google Drive to Downloads or a destination folder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_name": {
                        "type": "string"
                    },
                    "destination_dir": {
                        "type": "string"
                    }
                },
                "required": [
                    "file_name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_list_emails",
            "description": "List or search emails in Gmail (e.g. 'is:unread', 'from:alice').",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "max_results": {
                        "type": "integer"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_send_email",
            "description": "Send an email via Gmail.",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {
                        "type": "string"
                    },
                    "subject": {
                        "type": "string"
                    },
                    "body": {
                        "type": "string"
                    }
                },
                "required": [
                    "to",
                    "subject",
                    "body"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "tasks_list",
            "description": "List pending tasks/notes from Google Tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_results": {
                        "type": "integer"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "tasks_add",
            "description": "Add a new task or note to Google Tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string"
                    },
                    "notes": {
                        "type": "string"
                    }
                },
                "required": [
                    "title"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "tasks_complete",
            "description": "Mark a Google Task as completed by matching its title.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "Save a persistent fact or user preference (e.g., work folder, name, preferred editor) into long-term memory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string"
                    },
                    "value": {
                        "type": "string"
                    }
                },
                "required": [
                    "key",
                    "value"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_read",
            "description": "Read the text contents of a local file, optionally sliced to a 1-indexed line range.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "Optional 1-indexed starting line number."
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional 1-indexed inclusive ending line number."
                    },
                    "max_chars": {
                        "type": "integer"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_edit",
            "description": "Surgically edit an existing file by replacing an exact target substring with replacement text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "target": {
                        "type": "string",
                        "description": "Exact existing text to replace (including whitespace)."
                    },
                    "replacement": {
                        "type": "string",
                        "description": "New text to substitute for target."
                    },
                    "replace_all": {
                        "type": "boolean",
                        "description": "Set true to replace all occurrences (default false)."
                    }
                },
                "required": [
                    "path",
                    "target",
                    "replacement"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "grep_search",
            "description": "Search for a regex or text pattern across files in a workspace directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string"
                    },
                    "directory": {
                        "type": "string",
                        "description": "Directory to search (defaults to active workspace)."
                    },
                    "file_pattern": {
                        "type": "string",
                        "description": "Optional filename glob filter, e.g. '*.py'."
                    },
                    "max_results": {
                        "type": "integer"
                    },
                    "case_sensitive": {
                        "type": "boolean"
                    }
                },
                "required": [
                    "pattern"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_write",
            "description": "Create, overwrite, or append text to a local file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    },
                    "content": {
                        "type": "string"
                    },
                    "append": {
                        "type": "boolean"
                    }
                },
                "required": [
                    "path",
                    "content"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_list",
            "description": "List files and subdirectories in a local directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {
                        "type": "string"
                    },
                    "pattern": {
                        "type": "string"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_organize",
            "description": "Organize files in a folder into category subfolders (Images, Documents, Archives, Code, Audio, Video, Other).",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {
                        "type": "string"
                    },
                    "dry_run": {
                        "type": "boolean"
                    }
                },
                "required": [
                    "directory"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "file_delete",
            "description": "Permanently delete a local file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Execute a shell command or script in a scoped working directory with timeout protection.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string"
                    },
                    "working_dir": {
                        "type": "string"
                    },
                    "timeout_seconds": {
                        "type": "integer"
                    }
                },
                "required": [
                    "command"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_update_event",
            "description": "Update an upcoming Google Calendar event matching a search query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "new_title": {
                        "type": "string"
                    },
                    "new_start_time_iso": {
                        "type": "string"
                    },
                    "new_duration_minutes": {
                        "type": "integer"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_create_draft",
            "description": "Create a draft email in Gmail without sending it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {
                        "type": "string"
                    },
                    "subject": {
                        "type": "string"
                    },
                    "body": {
                        "type": "string"
                    }
                },
                "required": [
                    "to",
                    "subject",
                    "body"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "tasks_update",
            "description": "Update an existing Google Task matching its title.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "new_title": {
                        "type": "string"
                    },
                    "new_notes": {
                        "type": "string"
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "download_media",
            "description": (
                "Download videos, reels, shorts, images, carousels, or audio from a media link "
                "(YouTube, Facebook, Instagram, Threads, X/Twitter, Reddit, including /share/ links). "
                "If the user says 'download the last copied link', 'download from the copied link', "
                "'download the images from the link' without pasting a URL in chat, omit url or pass "
                "'clipboard' so it automatically reads the URL from the system clipboard."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The media URL to download. Omit or pass 'clipboard' to read from clipboard."
                    },
                    "format_key": {
                        "type": "string",
                        "enum": [
                            "best_mp4",
                            "1080p",
                            "720p",
                            "mp3",
                            "m4a"
                        ],
                        "description": "Optional format preset (defaults to 'best_mp4')."
                    },
                    "cookies_browser": {
                        "type": "string",
                        "enum": [
                            "None",
                            "Chrome",
                            "Edge",
                            "Firefox",
                            "Brave"
                        ],
                        "description": "Optional browser cookies for private or age-gated posts."
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "knowledge_search",
            "description": "Search Luna's persistent local Knowledge Base (uploaded PDF/Office/text/code documents, linked folders, and past chat sessions) for relevant excerpts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query or topic to look up in local knowledge."
                    },
                    "scope": {
                        "type": "string",
                        "enum": [
                            "all",
                            "documents",
                            "chats"
                        ],
                        "description": "Limit search to 'documents', 'chats', or 'all' (default)."
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of excerpts to return (default 5)."
                    }
                },
                "required": [
                    "query"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_reminder",
            "description": "Schedule a persistent date/time or recurring reminder (e.g., 'in 30 minutes', 'tomorrow at 9am', '2026-12-21 10:00').",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "What to remind the user about."
                    },
                    "when": {
                        "type": "string",
                        "description": "Natural language time or ISO datetime (e.g. 'in 20 minutes', 'tomorrow at 9am')."
                    },
                    "recurrence": {
                        "type": "string",
                        "enum": [
                            "once",
                            "daily",
                            "weekly"
                        ],
                        "description": "Recurrence pattern (defaults to 'once')."
                    }
                },
                "required": [
                    "message",
                    "when"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch and extract the readable text content of a public web page URL.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Public http:// or https:// URL to read."
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "Maximum characters to return (default 8000)."
                    }
                },
                "required": [
                    "url"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_data",
            "description": "Analyze a local CSV or Excel (.xlsx) file: summary statistics, groupby aggregations, correlations, or dark-themed PNG charts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to .csv or .xlsx file."
                    },
                    "operation": {
                        "type": "string",
                        "enum": [
                            "summary",
                            "groupby",
                            "correlation",
                            "chart"
                        ],
                        "description": "Analysis operation (defaults to 'summary')."
                    },
                    "group_by": {
                        "type": "string",
                        "description": "Column name to group by (for operation='groupby')."
                    },
                    "value_col": {
                        "type": "string",
                        "description": "Numeric column to aggregate (for operation='groupby')."
                    },
                    "chart_type": {
                        "type": "string",
                        "enum": [
                            "bar",
                            "line",
                            "hist",
                            "scatter",
                            "pie"
                        ]
                    },
                    "chart_x": {
                        "type": "string"
                    },
                    "chart_y": {
                        "type": "string"
                    }
                },
                "required": [
                    "path"
                ]
            }
        }
    }
]
