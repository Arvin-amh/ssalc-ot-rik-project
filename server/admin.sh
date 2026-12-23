#!/bin/sh
# ./admin.sh lists the accounts. ./admin.sh grant USERNAME opens the admin panel to that account.
cd "$(dirname "$0")" && exec docker compose exec -T app python -m app.admin "$@"
