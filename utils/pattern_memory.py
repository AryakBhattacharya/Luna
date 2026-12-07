import json
import os
from utils.paths import app_data_path


class PatternMemory:

    FILE_PATH = str(app_data_path("core/state/pattern_memory.json"))

    @classmethod
    def load(cls):

        if not os.path.exists(cls.FILE_PATH):
            return {}

        with open(cls.FILE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def save(cls, memory):
        os.makedirs(os.path.dirname(cls.FILE_PATH), exist_ok=True)
        with open(cls.FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(memory, f, indent=2)