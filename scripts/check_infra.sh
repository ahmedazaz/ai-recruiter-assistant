#!/usr/bin/env bash
# Smoke-test the local infrastructure. Run from the repo root:
#   ./scripts/check_infra.sh
# Exits non-zero if any check fails.
set -uo pipefail

cd "$(dirname "$0")/.."
[ -f .env ] || { echo "❌ .env not found (cp .env.example .env)"; exit 1; }
set -a; source .env; set +a

FAIL=0
pass() { printf "✅ %s\n" "$1"; }
fail() { printf "❌ %s\n" "$1"; FAIL=1; }
section() { printf "\n== %s ==\n" "$1"; }

psql_as() { # user password db sql
  docker compose exec -T -e PGPASSWORD="$2" postgres \
    psql -h localhost -U "$1" -d "$3" -tAc "$4" 2>&1
}

section "Containers"
for svc in postgres n8n; do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q "$svc" 2>/dev/null)" 2>/dev/null)
  [ "$status" = "healthy" ] && pass "$svc is healthy" || fail "$svc health: ${status:-not running}"
done

section "PostgreSQL"
v=$(psql_as "$RECRUITER_DB_USER" "$RECRUITER_DB_PASSWORD" "$RECRUITER_DB_NAME" \
      "SELECT extversion FROM pg_extension WHERE extname='vector'")
[[ "$v" =~ ^[0-9.]+$ ]] && pass "pgvector $v enabled in '$RECRUITER_DB_NAME'" || fail "pgvector missing: $v"

d=$(psql_as "$RECRUITER_DB_USER" "$RECRUITER_DB_PASSWORD" "$RECRUITER_DB_NAME" \
      "SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector")
[ "$d" = "1" ] && pass "vector distance works ([1,2,3] <-> [1,2,4] = 1)" || fail "vector query failed: $d"

out=$(psql_as "$N8N_DB_USER" "$N8N_DB_PASSWORD" "$RECRUITER_DB_NAME" "SELECT 1")
[[ "$out" == *"permission denied"* ]] && pass "isolation: n8n role cannot connect to '$RECRUITER_DB_NAME'" \
  || fail "isolation broken: n8n role reached '$RECRUITER_DB_NAME' ($out)"

out=$(psql_as "$RECRUITER_DB_USER" "$RECRUITER_DB_PASSWORD" "$N8N_DB_NAME" "SELECT 1")
[[ "$out" == *"permission denied"* ]] && pass "isolation: recruiter role cannot connect to '$N8N_DB_NAME'" \
  || fail "isolation broken: recruiter role reached '$N8N_DB_NAME' ($out)"

section "n8n"
code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${N8N_PORT}/healthz")
[ "$code" = "200" ] && pass "n8n reachable at http://localhost:${N8N_PORT}" || fail "n8n /healthz returned $code"

section "Ollama (reached from inside the n8n container)"
# Runs inside the container, so this proves container -> host networking works.
node_in_n8n() { docker compose exec -T -e U="$OLLAMA_BASE_URL" -e M="$1" n8n node -e "$2" 2>&1; }

tags=$(node_in_n8n "" "fetch(process.env.U+'/api/tags').then(r=>r.json()).then(j=>console.log(j.models.map(m=>m.name).join(' '))).catch(e=>{console.log('ERR '+e.cause?.code);process.exit(1)})")
if [[ "$tags" == ERR* || -z "$tags" ]]; then
  fail "cannot reach Ollama at $OLLAMA_BASE_URL ($tags)"
else
  pass "Ollama reachable at $OLLAMA_BASE_URL"
  for m in "$LLM_MODEL" "$EMBED_MODEL"; do
    [[ " $tags " == *" $m "* || " $tags " == *" $m:latest "* ]] && pass "model available: $m" || fail "model not pulled: $m (ollama pull $m)"
  done
fi

dim=$(node_in_n8n "$EMBED_MODEL" "fetch(process.env.U+'/api/embed',{method:'POST',body:JSON.stringify({model:process.env.M,input:'Senior Python developer with RAG experience'})}).then(r=>r.json()).then(j=>console.log(j.embeddings[0].length)).catch(e=>{console.log('ERR '+e.message);process.exit(1)})")
[ "$dim" = "$EMBED_DIM" ] && pass "embedding dim = $dim (matches EMBED_DIM)" || fail "embedding dim '$dim' != EMBED_DIM $EMBED_DIM"

gen=$(node_in_n8n "$LLM_MODEL" "const t=Date.now();fetch(process.env.U+'/api/generate',{method:'POST',body:JSON.stringify({model:process.env.M,prompt:'Return JSON {\"skills\":[...]} for: I build APIs with Python and FastAPI.',format:'json',stream:false,options:{temperature:0}})}).then(r=>r.json()).then(j=>{const o=JSON.parse(j.response);console.log(((Date.now()-t)/1000).toFixed(1)+'s '+JSON.stringify(o))}).catch(e=>{console.log('ERR '+e.message);process.exit(1)})")
[[ "$gen" == ERR* || -z "$gen" ]] && fail "LLM JSON generation failed: $gen" || pass "LLM returned valid JSON in $gen"

printf "\n"
[ $FAIL -eq 0 ] && echo "All checks passed." || { echo "Some checks failed."; exit 1; }
