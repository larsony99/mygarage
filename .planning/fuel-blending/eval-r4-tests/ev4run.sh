#!/bin/sh
# Evaluator r4 runner on CT236. Usage: ev4run.sh <sqlite|pg> <logfile> <pytest args...>
# Layout: /root/mg-eval4 = git archive of feat HEAD (backend + docker-compose.test.yml);
# test_ev4_calc_sweep.py -> backend/tests/unit/services/, the other two ->
# backend/tests/integration/routes/. Existing mygarage-test:local image (no dep change).
cd /root/mg-eval4 || exit 2
LEG=$1; LOG=$2; shift 2
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
if [ "$LEG" = sqlite ]; then
  find backend -maxdepth 1 -name 'test_mygarage.db*' -delete
  docker compose -f docker-compose.test.yml -p mgeval4 run --rm -T --no-deps mygarage-test \
    env -u TEST_DATABASE_URL -u PGHOST pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
  echo "exit=$?" >> "$LOG"
else
  docker compose -f docker-compose.test.yml -p mgeval4 run --rm -T mygarage-test \
    pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
  RC=$?
  docker compose -f docker-compose.test.yml -p mgeval4 down -v --remove-orphans >/dev/null 2>&1
  echo "exit=$RC" >> "$LOG"
fi
