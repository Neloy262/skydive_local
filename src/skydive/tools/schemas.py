"""OpenAI function-calling schemas for Skydive's 18 macOS tools."""

from __future__ import annotations

from typing import Any


def get_tool_schemas() -> list[dict[str, Any]]:
    """Return OpenAI function-calling schemas for all 18 macOS tools."""
    return [
        {
            "type": "function",
            "function": {
                "name": "open_app",
                "description": "Launch or focus a standalone macOS app ONLY when no website, URL, or search is requested (e.g. Calculator, Discord, Calendar). NEVER call open_app for a browser (Safari/Brave/Chrome) before web_search or open_url, and NEVER call open_app before search_in_app — those tools already open the app/browser.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "macOS app name.",
                        }
                    },
                    "required": ["app_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_in_app",
                "description": "Open a desktop app (App Store, Maps, Dictionary, Notes, System Settings, Finder, Music) and search inside it. For websites, use web_search.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "Desktop app name.",
                        },
                        "query": {
                            "type": "string",
                            "description": "Search query.",
                        },
                    },
                    "required": ["app_name", "query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "quit_app",
                "description": "Quit a running macOS app (requires confirmation).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "App name to quit.",
                        }
                    },
                    "required": ["app_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_url",
                "description": "Open an http/https URL in a browser and return page UI elements. Already opens the browser.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Web URL.",
                        },
                        "browser": {
                            "type": "string",
                            "description": "Optional browser name (Safari, Brave Browser, Helium, Google Chrome).",
                        },
                    },
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search Google, YouTube, DuckDuckGo, GitHub, or Wikipedia in a browser and return page UI elements. Already opens the browser.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query.",
                        },
                        "engine": {
                            "type": "string",
                            "enum": ["google", "youtube", "duckduckgo", "github", "wikipedia"],
                            "description": "Search engine (default google).",
                        },
                        "browser": {
                            "type": "string",
                            "description": "Optional browser name (Safari, Brave Browser, Helium, Google Chrome).",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "system_control",
                "description": "Check status (battery, disk, volume, dark mode) or control volume, mute, dark mode, clipboard (set_clipboard writes value directly), selected text, notifications, screenshots, or System Settings panes.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "status",
                                "set_volume",
                                "mute",
                                "unmute",
                                "dark_mode_on",
                                "dark_mode_off",
                                "toggle_dark_mode",
                                "get_clipboard",
                                "set_clipboard",
                                "get_selected_text",
                                "notify",
                                "screenshot",
                                "open_settings",
                            ],
                            "description": "System action.",
                        },
                        "value": {
                            "type": "string",
                            "description": "Optional value (0-100 volume, clipboard/notification text, or pane like wifi/bluetooth/accessibility).",
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "find_files",
                "description": "Search local files via Spotlight (mdfind) and optionally reveal the first match in Finder.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Filename or search term.",
                        },
                        "directory": {
                            "type": "string",
                            "description": "Optional folder (e.g. ~/Documents).",
                        },
                        "reveal_first": {
                            "type": "boolean",
                            "description": "Reveal first match in Finder.",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_note",
                "description": "Create a note in Apple Notes.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Note title."},
                        "body": {"type": "string", "description": "Note body."},
                    },
                    "required": ["title", "body"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_ui_elements",
                "description": "List Accessibility UI elements with [id] numbers for the active or specified app.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "description": "Optional app to focus first."},
                        "query": {
                            "type": "string",
                            "description": "Optional keyword/label filter to find specific elements on dense pages (auto-falls back to Vision OCR if needed).",
                        },
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "click_ui_element",
                "description": "Click a UI element by its label and bracketed [id], optionally right-clicking, typing text, setting a slider value, or pressing Enter.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_label": {"type": "string", "description": "Exact label of the element you want to click (or role/description if unlabeled, e.g. '7', 'Multiply', 'Save Config', 'Search box')."},
                        "element_id": {"type": "integer", "description": "Numeric [id] matching target_label."},
                        "double_click": {"type": "boolean", "description": "Double-click if true."},
                        "right_click": {"type": "boolean", "description": "Right-click (context menu) if true."},
                        "text": {"type": "string", "description": "Optional text to type after clicking."},
                        "press_enter": {"type": "boolean", "description": "Press Return after clicking/typing."},
                        "slider_value": {"type": "string", "description": "Optional target value or percentage (e.g. '75' or '50%') when target is an AXSlider."},
                    },
                    "required": ["target_label", "element_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "keyboard_input",
                "description": "Type text into the focused field and/or press a macOS shortcut (e.g. cmd+t, escape).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to type."},
                        "hotkey": {"type": "string", "description": "Shortcut like cmd+l or escape."},
                        "press_enter": {"type": "boolean", "description": "Press Return after typing."},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_control",
                "description": "Read active browser tab URL/title (get_current_tab), navigate (back/forward/reload), or manage tabs (new_tab/close_tab/next_tab/prev_tab).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "get_current_tab",
                                "back",
                                "forward",
                                "reload",
                                "new_tab",
                                "close_tab",
                                "next_tab",
                                "prev_tab",
                            ],
                            "description": "Browser action.",
                        },
                        "browser": {"type": "string", "description": "Optional browser name."},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_screen_ocr",
                "description": "Run Apple Vision OCR on screen to get clickable [id] elements when Accessibility UI is empty or misses canvas text.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "scroll_view",
                "description": "Scroll active window (down/up/left/right/top/bottom) and return newly visible UI elements.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "direction": {
                            "type": "string",
                            "enum": ["down", "up", "left", "right", "top", "bottom"],
                            "description": "Scroll direction.",
                        },
                        "amount": {"type": "integer", "description": "Scroll lines (default 6)."},
                    },
                    "required": ["direction"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "window_control",
                "description": "List, focus/unminimize, tile, resize, center, minimize, maximize, or fullscreen app windows.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "list_windows",
                                "focus_window",
                                "left_half",
                                "right_half",
                                "top_half",
                                "bottom_half",
                                "maximize",
                                "center",
                                "minimize",
                                "fullscreen",
                                "restore",
                            ],
                            "description": "Window layout or focus action. focus_window brings a matching window to front and unminimizes it.",
                        },
                        "app_name": {
                            "type": "string",
                            "description": "Optional app name to filter or focus.",
                        },
                        "window_title": {
                            "type": "string",
                            "description": "Optional window title substring for focus_window.",
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "app_menu",
                "description": "List or invoke native macOS app menu bar commands (e.g. 'File > Export as PDF...', 'View > Show Sidebar') directly without guessing shortcuts.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list", "click"],
                            "description": "Menu bar action.",
                        },
                        "path": {
                            "type": "string",
                            "description": "Menu path for click (e.g. 'File > Export as PDF...' or item title).",
                        },
                        "app_name": {
                            "type": "string",
                            "description": "Optional app name (defaults to frontmost app).",
                        },
                        "query": {
                            "type": "string",
                            "description": "Optional keyword filter when listing menu items.",
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_applescript",
                "description": "Run custom AppleScript (requires confirmation).",
                "parameters": {
                    "type": "object",
                    "properties": {"script": {"type": "string", "description": "AppleScript code."}},
                    "required": ["script"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_shell",
                "description": "Run a macOS zsh command (requires confirmation; never use for clipboard, volume, or opening apps).",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string", "description": "zsh command."}},
                    "required": ["command"],
                },
            },
        },
    ]
