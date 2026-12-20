#!/bin/sh
# Evaluator r2: the generator's 7 "environment" failures on clean v3.12.1 (base worktree), SQLite.
cd /root/mg-eval/base || exit 2
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
docker compose -f docker-compose.test.yml -p mgeval run --rm -T --no-deps mygarage-test \
  env -u TEST_DATABASE_URL -u PGHOST pytest -p no:cacheprovider -q -r fE \
  tests/unit/utils/test_url_validation.py tests/unit/services/test_is_private_address.py > "$1" 2>&1
echo "exit=$?" >> "$1"
echo "== git describe: $(git log --oneline -1)" >> "$1"
