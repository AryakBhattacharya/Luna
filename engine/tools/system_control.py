import ctypes
import datetime
import os
import subprocess
import urllib.parse

import httpx
import psutil
import pygetwindow as gw


class SystemControl:
    """
    Windows desktop control utilities for Jarvis-style automation.
    """

    # ------------------------------
    # VOLUME
    # ------------------------------
    @staticmethod
    def _press_key(vk_code: int, times: int = 1):
        KEYEVENTF_KEYUP = 0x0002
        for _ in range(times):
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)

    @staticmethod
    def _get_volume_interface():
        try:
            import comtypes
            from ctypes import cast, POINTER
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

            comtypes.CoInitialize()
            devices = AudioUtilities.GetSpeakers()
            # pycaw >= 2025 exposes EndpointVolume directly on AudioDevice; older uses .Activate()
            if hasattr(devices, "EndpointVolume"):
                return devices.EndpointVolume
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            return cast(interface, POINTER(IAudioEndpointVolume))
        except Exception:
            return None

    @staticmethod
    def volume_set(level: int):
        level = max(0, min(100, int(level)))
        vol = SystemControl._get_volume_interface()
        if vol is not None:
            vol.SetMasterVolumeLevelScalar(level / 100.0, None)
            return f"Volume set to {level}%."
        return "Exact volume control requires 'pycaw'. Use volume up/down/mute instead."

    @staticmethod
    def volume_up():
        vol = SystemControl._get_volume_interface()
        if vol is not None:
            current = round(vol.GetMasterVolumeLevelScalar() * 100)
            return SystemControl.volume_set(min(100, current + 10))
        SystemControl._press_key(0xAF, times=5)
        return "Volume increased."

    @staticmethod
    def volume_down():
        vol = SystemControl._get_volume_interface()
        if vol is not None:
            current = round(vol.GetMasterVolumeLevelScalar() * 100)
            return SystemControl.volume_set(max(0, current - 10))
        SystemControl._press_key(0xAE, times=5)
        return "Volume decreased."

    @staticmethod
    def volume_mute():
        vol = SystemControl._get_volume_interface()
        if vol is not None:
            muted = bool(vol.GetMute())
            vol.SetMute(0 if muted else 1, None)
            return "Volume unmuted." if muted else "Volume muted."
        SystemControl._press_key(0xAD, times=1)
        return "Volume mute toggled."

    # ------------------------------
    # MEDIA PLAYBACK
    # ------------------------------
    @staticmethod
    def media_control(action: str):
        vk_map = {
            "play_pause": (0xB3, "Toggled media play/pause."),
            "play": (0xB3, "Resumed media playback."),
            "pause": (0xB3, "Paused media playback."),
            "next": (0xB0, "Skipped to next track."),
            "previous": (0xB1, "Returned to previous track."),
            "stop": (0xB2, "Stopped media playback."),
        }
        entry = vk_map.get(action.lower().strip())
        if not entry:
            return f"Unknown media action: {action}"
        vk, msg = entry
        SystemControl._press_key(vk, times=1)
        return msg

    # ------------------------------
    # BRIGHTNESS
    # ------------------------------
    @staticmethod
    def set_brightness(level: int):
        level = max(0, min(100, int(level)))
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {level})",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            return f"Screen brightness set to {level}%."
        return "Could not adjust brightness (unsupported display or permissions)."

    # ------------------------------
    # POWER CONTROLS
    # ------------------------------
    @staticmethod
    def power_action(action: str):
        action = action.lower().strip()
        if action == "lock":
            ctypes.windll.user32.LockWorkStation()
            return "Workstation locked."
        if action == "sleep":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return "Putting PC to sleep."
        if action == "shutdown":
            subprocess.Popen(["shutdown", "/s", "/t", "10"])
            return "Shutting down in 10 seconds (run `shutdown /a` to cancel)."
        if action == "restart":
            subprocess.Popen(["shutdown", "/r", "/t", "10"])
            return "Restarting in 10 seconds (run `shutdown /a` to cancel)."
        return f"Unknown power action: {action}"

    # ------------------------------
    # WIFI / BLUETOOTH / AIRPLANE
    # ------------------------------
    @staticmethod
    def wifi_settings():
        os.system("start ms-settings:network-wifi")
        return "Opened Wi-Fi settings."

    @staticmethod
    def wifi_on():
        result = os.system('netsh interface set interface "Wi-Fi" enabled')
        if result != 0:
            return "Administrator permission is required to enable Wi-Fi."
        return "Wi-Fi turned on."

    @staticmethod
    def wifi_off():
        result = os.system('netsh interface set interface "Wi-Fi" disabled')
        if result != 0:
            return "Administrator permission is required to disable Wi-Fi."
        return "Wi-Fi turned off."

    @staticmethod
    def bluetooth_settings():
        os.system("start ms-settings:bluetooth")
        return "Opened Bluetooth settings."

    @staticmethod
    def bluetooth_on():
        return SystemControl.bluetooth_settings()

    @staticmethod
    def bluetooth_off():
        return SystemControl.bluetooth_settings()

    @staticmethod
    def airplane_mode():
        os.system("start ms-settings:network-airplanemode")
        return "Opened Airplane Mode settings."

    @staticmethod
    def airplane_on():
        return SystemControl.airplane_mode()

    @staticmethod
    def airplane_off():
        return SystemControl.airplane_mode()

    # ------------------------------
    # WINDOW & PROCESS MANAGEMENT
    # ------------------------------
    @staticmethod
    def list_windows():
        titles = [w.title for w in gw.getAllWindows() if w.title and w.title.strip()]
        if not titles:
            return "No open windows found."
        return "Open windows: " + ", ".join(titles[:15])

    @staticmethod
    def window_action(action: str, title: str = ""):
        action = action.lower().strip()
        if action == "list":
            return SystemControl.list_windows()

        matches = [w for w in gw.getAllWindows() if title.lower() in (w.title or "").lower()]
        if not matches:
            return f"No window matching '{title}' found."

        win = matches[0]
        if action == "focus":
            if win.isMinimized:
                win.restore()
            win.activate()
            return f"Focused '{win.title}'."
        if action == "minimize":
            win.minimize()
            return f"Minimized '{win.title}'."
        if action == "maximize":
            win.maximize()
            return f"Maximized '{win.title}'."
        if action == "close":
            win.close()
            return f"Closed '{win.title}'."
        return f"Unsupported window action: {action}"

    @staticmethod
    def close_app(app_name: str):
        target = app_name.lower().strip()
        killed = 0
        for proc in psutil.process_iter(["name"]):
            name = (proc.info.get("name") or "").lower()
            if target in name:
                try:
                    proc.terminate()
                    killed += 1
                except Exception:
                    pass
        if killed:
            return f"Closed {killed} process(es) matching '{app_name}'."
        return f"No running process found matching '{app_name}'."

    # ------------------------------
    # CLIPBOARD & SCREENSHOT
    # ------------------------------
    @staticmethod
    def clipboard_read():
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
            capture_output=True,
            text=True,
        )
        content = (res.stdout or "").strip()
        return content if content else "Clipboard is empty."

    @staticmethod
    def clipboard_write(text: str):
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
            input=text,
            text=True,
            check=False,
        )
        return "Copied text to clipboard."

    @staticmethod
    def take_screenshot(save_path: str = ""):
        if not save_path:
            pictures = os.path.join(os.path.expanduser("~"), "Pictures")
            os.makedirs(pictures, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            save_path = os.path.join(pictures, f"luna_screenshot_{stamp}.png")

        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
            f"$bmp.Save('{save_path}'); $g.Dispose(); $bmp.Dispose()"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True)
        if res.returncode == 0 and os.path.exists(save_path):
            return f"Screenshot saved to {save_path}"
        return f"Failed to capture screenshot: {res.stderr.strip()}"

    # ------------------------------
    # FILE SEARCH & WEB SEARCH
    # ------------------------------
    @staticmethod
    def search_files(query: str, directory: str = "", max_results: int = 8):
        roots = [directory] if directory and os.path.exists(directory) else [
            os.path.join(os.path.expanduser("~"), "Desktop"),
            os.path.join(os.path.expanduser("~"), "Documents"),
            os.path.join(os.path.expanduser("~"), "Downloads"),
        ]
        q = query.lower()
        hits = []
        for root in roots:
            if not os.path.exists(root):
                continue
            for dirpath, _, filenames in os.walk(root):
                for fn in filenames:
                    if q in fn.lower():
                        hits.append(os.path.join(dirpath, fn))
                        if len(hits) >= max_results:
                            return "Found files:\n" + "\n".join(hits)
        return "Found files:\n" + "\n".join(hits) if hits else f"No files matching '{query}' found."

    @staticmethod
    def web_search(query: str):
        import html
        import re
        import xml.etree.ElementTree as ET

        q_clean = (query or "").strip()
        if not q_clean:
            return "Please provide a search query."

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }

        # 1. Real-time weather shortcut via wttr.in
        if "weather" in q_clean.lower():
            try:
                loc_match = re.search(r"\b(?:in|for|at)\s+([a-zA-Z\s]+)", q_clean, re.IGNORECASE)
                if loc_match:
                    loc = urllib.parse.quote(loc_match.group(1).strip())
                else:
                    from utils.location import get_current_location
                    city = get_current_location().get("city", "")
                    loc = urllib.parse.quote(city) if city else ""
                w_resp = httpx.get(
                    f"https://wttr.in/{loc}?format=3",
                    headers={"User-Agent": "curl/8.0"},
                    timeout=8,
                )
                if w_resp.status_code == 200 and w_resp.text.strip():
                    return w_resp.text.strip()
            except Exception:
                pass

        results = []
        image_urls = []

        def _add_image(url: str) -> None:
            u = html.unescape((url or "").strip())
            if not u.startswith("https://"):
                return
            lower_u = u.lower()
            if any(skip in lower_u for skip in ("googlelogo", "favicon", "gstatic.com/images/branding", "1x1", "pixel")):
                return
            if u not in image_urls and len(image_urls) < 3:
                image_urls.append(u)

        # 2. Web Search (titles, links & snippets)
        try:
            ddg_resp = httpx.post(
                "https://html.duckduckgo.com/html/",
                data={"q": q_clean},
                headers=headers,
                timeout=8,
                follow_redirects=True,
            )
            if ddg_resp.status_code == 200 and ddg_resp.text:
                body = ddg_resp.text
                title_links = re.findall(
                    r'class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                    body,
                    re.DOTALL | re.IGNORECASE,
                )
                snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', body, re.DOTALL | re.IGNORECASE)
                for idx, raw_snip in enumerate(snippets[:6]):
                    snip = html.unescape(re.sub(r"<[^>]+>", " ", raw_snip))
                    snip = " ".join(snip.split()).strip()
                    if not snip or len(snip) < 15:
                        continue
                    title, link = "", ""
                    if idx < len(title_links):
                        raw_href, raw_title = title_links[idx]
                        title = html.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
                        href = html.unescape(raw_href).strip()
                        m_uddg = re.search(r"[?&]uddg=([^&]+)", href)
                        if m_uddg:
                            link = urllib.parse.unquote(m_uddg.group(1))
                        elif href.startswith("http"):
                            link = href
                    if title and link:
                        results.append(f"{len(results) + 1}. [{title}]({link}): {snip}")
                    elif title:
                        results.append(f"{len(results) + 1}. {title}: {snip}")
                    else:
                        results.append(f"{len(results) + 1}. {snip}")
        except Exception:
            pass

        # 3. Google News RSS fallback for live/current-events queries
        if len(results) < 2:
            try:
                rss_resp = httpx.get(
                    "https://news.google.com/rss/search",
                    params={"q": q_clean, "hl": "en-US", "gl": "US", "ceid": "US:en"},
                    headers=headers,
                    timeout=8,
                    follow_redirects=True,
                )
                if rss_resp.status_code == 200 and rss_resp.text:
                    root = ET.fromstring(rss_resp.text)
                    for item in root.findall(".//item")[:4]:
                        title = (item.findtext("title") or "").strip()
                        link = (item.findtext("link") or "").strip()
                        pub = (item.findtext("pubDate") or "").strip()
                        if title:
                            label = f"[{title}]({link})" if link else title
                            entry = f"{len(results) + 1}. {label}" + (f" ({pub})" if pub else "")
                            results.append(entry)
            except Exception:
                pass

        # 4. Image extraction (Bing Images / Google Images) for visual queries
        try:
            img_resp = httpx.get(
                "https://www.bing.com/images/search",
                params={"q": q_clean, "form": "HDRSC2", "first": "1"},
                headers=headers,
                timeout=6,
                follow_redirects=True,
            )
            if img_resp.status_code == 200 and img_resp.text:
                for m_url in re.findall(r'murl(?:&quot;|"):\s*(?:&quot;|")(https://[^"&]+)', img_resp.text):
                    _add_image(m_url)
        except Exception:
            pass

        # 4. Wikipedia REST summary & image fallback for entity/encyclopedic queries
        try:
            wiki_query = re.sub(
                r"^(who is|who was|what is|what's|tell me about|height of|age of)\s+",
                "",
                q_clean,
                flags=re.IGNORECASE,
            ).strip(" ?.")
            wiki_slug = urllib.parse.quote(wiki_query.replace(" ", "_"))
            if wiki_slug:
                w_resp = httpx.get(
                    f"https://en.wikipedia.org/api/rest_v1/page/summary/{wiki_slug}",
                    headers={"User-Agent": "LunaAssistant/1.0"},
                    timeout=8,
                )
                if w_resp.status_code == 200:
                    w_data = w_resp.json() or {}
                    extract = (w_data.get("extract") or "").strip()
                    if extract and len(results) < 4:
                        results.append(f"{len(results) + 1}. Wikipedia: {extract}")
                    thumb = (w_data.get("thumbnail") or {}).get("source", "")
                    orig = (w_data.get("originalimage") or {}).get("source", "")
                    _add_image(thumb or orig)
        except Exception:
            pass

        if not results and not image_urls:
            return f"I couldn't fetch live Google results for '{q_clean}' right now."

        parts = []
        if results:
            parts.append("Results:\n" + "\n".join(results[:6]))
        if image_urls:
            parts.append("Images:\n" + "\n".join(f"- {u}" for u in image_urls))
        return "\n\n".join(parts)

    @staticmethod
    def get_system_info():
        from utils.location import get_current_location
        cpu = psutil.cpu_percent(interval=0.2)
        mem = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        loc = get_current_location()

        parts = [
            f"CPU: {cpu}%",
            f"RAM: {mem.percent}% used ({round(mem.available / (1024**3), 1)} GB free)",
        ]
        if battery is not None:
            plug = "plugged in" if battery.power_plugged else "on battery"
            parts.append(f"Battery: {battery.percent}% ({plug})")
        if loc.get("city"):
            parts.append(f"Location: {loc['city']}, {loc.get('region', '')}, {loc.get('country', '')}")
        return " | ".join(parts)
