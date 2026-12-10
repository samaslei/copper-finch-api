"""One module per feature. Each exposes a Flask blueprint registered here."""

from flask import Flask

from features import account, feedback, grades, records, sync, targets, terms, work_items


def register_features(app: Flask) -> None:
    # Specific routes first so they are not shadowed by the generated /api/<table> routes.
    for module in (account, sync, grades, targets, terms, work_items, feedback, records):
        app.register_blueprint(module.blueprint)
