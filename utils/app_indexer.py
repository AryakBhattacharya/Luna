import os

from utils.cache_manager import get_cache

_APP_INDEX_TTL_SECONDS = 600


class AppIndexer:

    @staticmethod
    def build_index(force_refresh: bool = False):
        cache = get_cache()
        if not force_refresh:
            cached = cache.get("app_index", "start_menu")
            if isinstance(cached, dict) and cached:
                return cached

        app_index = {}

        start_menu_paths = [
            os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
            r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"
        ]

        for base in start_menu_paths:

            if not os.path.exists(base):
                continue

            for root, dirs, files in os.walk(base):

                for file in files:

                    if file.endswith(".lnk"):

                        name = file.replace(".lnk", "").lower()
                        path = os.path.join(root, file)

                        app_index[name] = path

        if app_index:
            cache.set("app_index", "start_menu", app_index, ttl_seconds=_APP_INDEX_TTL_SECONDS)
        return app_index