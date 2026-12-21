#!/bin/sh
# Evaluator r5 runner on CT236. Usage: ev5run.sh <tree> <sqlite|pg> <logfile> <pytest args...>
# Layout: /root/mg-eval5/<tree> = git archive of a ref (backend + docker-compose.test.yml)
# plus eval-r5-tests copied in (sweep -> tests/unit/services/, eval_r5 -> tests/integration/routes/,
# test_ev5_migration_* -> tests/migrations/). IMAGE env picks the test image
# (default mygarage-test:local; rebased trees use mgeval5-test:rebased, built with pyotp).
TREE=$1; LEG=$2; LOG=$3; shift 3
cd /root/mg-eval5/$TREE || exit 2
IMAGE=${IMAGE:-mygarage-test:local}
cat > compose.ev5.yml <<EOF
services:
  mygarage-test:
    image: $IMAGE
EOF
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
DC="docker compose -f docker-compose.test.yml -f compose.ev5.yml -p mgeval5"
if [ "$LEG" = sqlite ]; then
  find backend -maxdepth 1 -name 'test_mygarage.db*' -delete
  $DC run --rm -T --no-deps mygarage-test \
    env -u TEST_DATABASE_URL -u PGHOST pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
  echo "exit=$?" >> "$LOG"
else
  $DC run --rm -T mygarage-test pytest -p no:cacheprovider -q -r fE "$@" > "$LOG" 2>&1
  RC=$?
  $DC down -v --remove-orphans >/dev/null 2>&1
  echo "exit=$RC" >> "$LOG"
fi
