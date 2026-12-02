from typing import Any

from flask import current_app


def store() -> Any:
    return current_app.extensions["copper_finch_store"]
