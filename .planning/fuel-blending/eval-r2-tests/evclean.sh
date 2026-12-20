#!/bin/sh
# Evaluator r2 cleanup on CT236. Touches only the eval stack and the generator's test leftovers.
cd /root/mg-eval && docker compose -f docker-compose.test.yml -p mgeval down -v --remove-orphans
cd /root
for p in mgtest mgtest2 mygarage-test; do
  if docker ps -a --filter "label=com.docker.compose.project=$p" -q | grep -q .; then
    docker ps -a --filter "label=com.docker.compose.project=$p" -q | xargs docker rm -f
  fi
done
docker network ls --format '{{.Name}}' | grep -E '^(mgeval|mgtest|mgtest2)_' | xargs -r docker network rm
docker volume ls -q | grep -E '^(mgeval|mgtest|mgtest2)_' | xargs -r docker volume rm
rm -rf /root/mg-eval /root/mg-test /root/mg-test2
rm -f /root/mgtest-build.log /root/mgtest-pg-full.log /root/mgtest-pg-full2.log /root/mgtest-pg-full3.log /root/mgtest-sqlite-full.log /root/run-full.sh /root/run-sqlite.sh
rm -f /root/ev-adv-sqlite.log /root/ev-adv-pg.log /root/ev-172-pg.log /root/ev-cross-sqlite.log /root/ev-cross-pg.log /root/ev-base-env.log /root/ev-full-sqlite.log /root/ev-full-pg.log /root/ev-lint.log
rm -f /root/evrun.sh /root/evtail.sh /root/evcross.sh /root/evbase.sh /root/evlint.sh /root/evclean.sh
echo "== after cleanup"; ls /root; docker compose ls -a; docker ps -a --format '{{.Names}} {{.Status}}'
