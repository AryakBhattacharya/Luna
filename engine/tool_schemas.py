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
            "description": "Search the web for real-time information or open a browser search.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string"
                    },
                    "open_browser": {
                        "type": "boolean"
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
    }
]
