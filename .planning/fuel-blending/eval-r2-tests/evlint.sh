#!/bin/sh
# Evaluator r2: backend lint + authz tripwire on the feature branch (no eval test file).
cd /root/mg-eval || exit 2
export MYGARAGE_TEST_UID=0 MYGARAGE_TEST_GID=0
docker compose -f docker-compose.test.yml -p mgeval run --rm -T --no-deps mygarage-test sh -c '
  echo "== ruff format --check"; ruff format --check --exclude tests/integration/routes/test_fuel_blending_eval_r2.py --exclude eval172_crossversion.py . | tail -3
  echo "== ruff check"; ruff check --exclude tests/integration/routes/test_fuel_blending_eval_r2.py --exclude eval172_crossversion.py . | tail -3
  echo "== authz tripwire"; python tools/authz_tripwire.py; echo "tripwire exit=$?"
' > "$1" 2>&1
echo "exit=$?" >> "$1"
