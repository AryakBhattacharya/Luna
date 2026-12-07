import json
import os


class EventLogger:
    """
    Appends structured interaction events
    to interaction_log.json
    """

    def __init__(self):
        from utils.paths import app_data_path

        self.log_path = str(app_data_path("core/state/interaction_log.json"))

    def log_event(self, event: dict):

        if not os.path.exists(self.log_path):
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "w", encoding="utf-8") as f:
                json.dump([], f)

        with open(self.log_path, "r+", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError:
                data = []

            data.append(event)

            f.seek(0)
            json.dump(data, f, indent=2)
            f.truncate()