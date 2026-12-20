#!/bin/sh
# Evaluator r2 runner. Usage: evrun.sh <leg sqlite|pg> <logfile> <pytest args...>
cd /root/mg-eval || exit 2
LEG=$1; LOG=$2; shift 2
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
if [ "$LEG" = sqlite ]; then
  find backend -maxdepth 1 -name 'test_mygarage.db*' -delete
  docker compose -f docker-compose.test.yml -p mgeval run --rm -T --no-deps mygarage-test \
    env -u TEST_DATABASE_URL -u PGHOST pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
else
  docker compose -f docker-compose.test.yml -p mgeval run --rm -T mygarage-test \
    pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
fi
echo "exit=$?" >> "$LOG"
