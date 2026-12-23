"""Choose who may open the admin panel. Only someone with access to the server can run this.

    python -m app.admin            list the accounts
    python -m app.admin grant USERNAME
    python -m app.admin revoke USERNAME
"""
import os
import sys
from pathlib import Path

from .store import Store


def main(arguments: list[str]) -> None:
    store = Store(Path(os.environ.get("DATA_DIR", "data")) / "classes.db", os.environ["APP_SECRET"])
    if len(arguments) == 2 and arguments[0] in ("grant", "revoke"):
        user = store.user_named(arguments[1])
        if user is None:
            raise SystemExit("No such account. Sign in with it once in the bot or the web app, then try again.")
        store.set_admin(user["id"], arguments[0] == "grant")
    elif arguments:
        raise SystemExit(__doc__)
    for user in store.users():
        print(user["username"], "(admin)" if user["admin"] else "")


if __name__ == "__main__":
    main(sys.argv[1:])
