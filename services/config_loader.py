import json
from utils.paths import get_config_path


def load_model_config():
    config_path = get_config_path("config/model_config.json")

    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)