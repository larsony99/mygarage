#!/bin/sh
# Evaluator r2: migration 172 on the real v3.12.1 schema + v3.12.1 code on the migrated DB.
# Usage: evcross.sh <sqlite|pg> <logfile>
cd /root/mg-eval || exit 2
LEG=$1; LOG=$2
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
if [ "$LEG" = sqlite ]; then
  URL=sqlite:////tmp/eval172.db
  DEPS=--no-deps
else
  URL=postgresql+psycopg2://mygarage@postgres-test:5432/mygarage_test
  DEPS=
fi
docker compose -f docker-compose.test.yml -p mgeval run --rm -T $DEPS \
  -v /root/mg-eval/base/backend:/base -v /root/mg-eval/backend/eval172_crossversion.py:/eval.py:ro \
  -e EVAL_DB_URL=$URL mygarage-test sh -c '
    set -e
    find /tmp -maxdepth 1 -name "eval172*" -delete
    echo "== phase old-create (v3.12.1 code)"; cd /base && PYTHONPATH=/base python /eval.py old-create
    echo "== phase migrate (feature code)";    cd /app  && PYTHONPATH=/app  python /eval.py migrate
    echo "== phase old-use (v3.12.1 code)";    cd /base && PYTHONPATH=/base python /eval.py old-use
  ' > "$LOG" 2>&1
echo "exit=$?" >> "$LOG"
