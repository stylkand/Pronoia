#!/usr/bin/env bash
# End-to-end check of the running stack. Usage: ./scripts/smoke.sh [base-url]
set -uo pipefail
BASE="${1:-http://localhost:${WEB_PORT:-8080}}"
pass=0; fail=0

check() {  # name, command...
  local name="$1"; shift
  if out=$("$@" 2>&1); then
    printf '  \033[32mok\033[0m    %s %s\n' "$name" "$out"; pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s %s\n' "$name" "$out"; fail=$((fail + 1))
  fi
}

echo "Pronoia smoke test against $BASE"

check "web page loads" bash -c "curl -sf '$BASE/' | grep -q '<title>Pronoia'"
check "api healthy" bash -c "curl -sf '$BASE/api/health' | grep -q '\"ok\": *true'"
check "data loaded" bash -c "curl -sf '$BASE/api/health' | grep -q '\"data_loaded\": *true' || { echo '(run: make ingest)'; exit 1; }"
[ "$fail" -eq 0 ] || { echo; echo "No data yet: run make ingest first, then make smoke again."; exit 1; }

check "summary" bash -c "
  s=\$(curl -sf '$BASE/api/summary') || exit 1
  total=\$(echo \"\$s\" | jq .total); inz=\$(echo \"\$s\" | jq .in_zone)
  [ \"\$total\" -gt 0 ] && echo \"(\$inz of \$total facilities in a flood zone)\""

check "municipality ranking" bash -c "
  n=\$(curl -sf '$BASE/api/municipalities' | jq length) && [ \"\$n\" -gt 0 ] && echo \"(\$n municipalities with exposed facilities)\""

check "buildings geojson" bash -c "
  n=\$(curl -sf '$BASE/api/buildings?min_risk=low' | jq '.features | length') && echo \"(\$n in-zone points)\""

check "building detail" bash -c "
  id=\$(curl -sf '$BASE/api/buildings?min_risk=low' | jq '.features[0].id // empty')
  [ -n \"\$id\" ] || id=\$(curl -sf '$BASE/api/buildings' | jq '.features[0].id')
  curl -sf \"$BASE/api/buildings/\$id\" | jq -e '.risk and (.nearby_floods | type == \"array\")' >/dev/null && echo \"(id \$id)\""

check "flood zone tile" bash -c "
  read -r lon lat < <(curl -sf '$BASE/api/meta' | jq -r '[(.bounds.west+.bounds.east)/2, (.bounds.south+.bounds.north)/2] | @tsv')
  z=10
  x=\$(awk -v l=\$lon -v z=\$z 'BEGIN{print int((l+180)/360*2^z)}')
  y=\$(awk -v la=\$lat -v z=\$z 'BEGIN{pi=atan2(0,-1); r=la*pi/180; print int((1-log(sin(r)/cos(r)+1/cos(r))/pi)/2*2^z)}')
  bytes=\$(curl -sf -o /dev/null -w '%{size_download}' \"$BASE/tiles/zones/\$z/\$x/\$y.pbf\") && echo \"(z\$z/\$x/\$y: \$bytes bytes)\""

check "search" bash -c "curl -sf '$BASE/api/search?q=%CF%83%CF%87' | jq -e 'type == \"array\"' >/dev/null"
check "csv export" bash -c "curl -sf '$BASE/api/export.csv?min_risk=low' | head -1 | grep -q 'id,name,kind,municipality,region,risk'"
check "bad filter rejected" bash -c "[ \"\$(curl -s -o /dev/null -w '%{http_code}' '$BASE/api/buildings?kind=bunker')\" = 400 ]"

echo
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
