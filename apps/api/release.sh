#!/bin/sh
# Fly release command: migrate as the owner, then provision/repair the limited
# runtime role before new machines start. Keep this as a single executable so
# Fly does not try to interpret shell operators in release_command.
set -eu

alembic upgrade head
python -m app.cli.provision_runtime_role