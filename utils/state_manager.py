import json
import os


class StateManager:
    """
    Handles loading and saving persistent personality state.
    """

    @staticmethod
    def _get_state_path():
        from utils.paths import app_data_path

        return str(app_data_path("core/state/persistent_state.json"))

    @classmethod
    def load_state(cls):
        path = cls._get_state_path()

        if not os.path.exists(path):
            return {}

        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def save_state(cls, state: dict):
        path = cls._get_state_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)

        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)