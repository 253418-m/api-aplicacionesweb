#!/usr/bin/env bash
set -euo pipefail
umask 077
production="$(cd "$(dirname "$0")/.." && pwd)"
rehearsal="$production/rehearsal"
frontend="$(cd "$1" && pwd)"
work="$(mktemp -d)"
export REHEARSAL_DIR="$work"
summary="${GITHUB_STEP_SUMMARY:-/dev/stdout}"
project="cms-rehearsal-${GITHUB_RUN_ID:-$$}"
dc=(docker compose --project-name "$project" --env-file "$work/settings.env"
    -f "$production/compose.yaml" -f "$production/compose.oci.yaml" -f "$rehearsal/compose.yaml")

cleanup() {
    status=$?
    if [[ -n "${sampler:-}" ]]; then kill "$sampler" 2>/dev/null || true; wait "$sampler" 2>/dev/null || true; fi
    if [[ -s "$work/stats.txt" ]]; then
        {
            printf '\n### Recursos muestreados\n\n'
            python3 "$rehearsal/metrics.py" "$work/stats.txt" || true
            printf '\n~~~\n'
            docker system df || true
            df -h "$work" || true
            printf '~~~\n'
        } | tee -a "$summary"
    fi
    if [[ -f "$work/settings.env" ]]; then
        "${dc[@]}" ps -a || true
        "${dc[@]}" exec -T proxy sh -c 'id; ls -ld /site /site/candidate /site/live; for link in candidate live; do if test -e "/site/$link/__cms-release.json"; then ls -lL "/site/$link/__cms-release.json"; fi; done' || true
        if (( status )); then "${dc[@]}" logs --tail=30 || true; fi
        "${dc[@]}" down --volumes --timeout 10 || true
    fi
    exit "$status"
}
trap cleanup EXIT

mkdir -p "$work/exports" "$work/site/releases" "$work/site/live" "$work/site/candidate"
chmod 755 "$work" "$work/site" "$work/site/"{releases,live,candidate}
sudo chown 10001 "$work/exports"
sudo chmod 1777 "$work/exports"
touch "$work/ca.crt"
chmod 644 "$work/ca.crt"
{
    printf 'API_HOST=api.test\nADMIN_HOST=admin.test\nPREVIEW_HOST=preview.test\nMETRICS_HOST=metrics.test\nPUBLIC_HOST=public.test\n'
    printf 'ACME_EMAIL=operator@example.invalid\nPUBLIC_SOURCES_DIR=%s\nRELEASE_EXPORT_DIR=%s/exports\nREHEARSAL_DIR=%s\n' "$frontend" "$work" "$work"
    password="$(openssl rand -hex 24)"
    printf 'CMS_POSTGRES_OWNER_PASSWORD=%s\nCMS_DATABASE_URL=postgresql+psycopg://cms_owner:%s@postgres:5432/cms_core\n' "$password" "$password"
    for key in JWT_SECRET_KEY GENERATOR_TOKEN REVIEW_AGENT_TOKEN REVIEW_CALLBACK_TOKEN PREVIEW_TICKET_SECRET METRICS_QUERY_TOKEN METRICS_ROUTE_SECRET; do
        printf '%s=%s\n' "$key" "$(openssl rand -hex 32)"
    done
    printf 'DELIVERY_SOURCE_REVISION=%064d\nGENERATOR_METRICS_ORIGIN=https://metrics.test\n' 0
} > "$work/settings.env"
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    while IFS='=' read -r key value; do
        case "$key" in
            *PASSWORD|*TOKEN|*SECRET|JWT_SECRET_KEY|CMS_DATABASE_URL) printf '::add-mask::%s\n' "$value" ;;
        esac
    done < "$work/settings.env"
fi
sed '1a\    local_certs' "$production/Caddyfile" > "$work/Caddyfile"
cat >> "$work/Caddyfile" <<'EOF'

public.test {
    root * /site/live
    file_server
}
candidate.test {
    root * /site/candidate
    file_server
}
EOF
chmod 644 "$work/Caddyfile"
# Ejecutar en una VM desechable. Los dominios de ensayo apuntan al proxy local.
printf '127.0.0.1 api.test preview.test metrics.test public.test candidate.test\n' | sudo tee -a /etc/hosts >/dev/null
export NO_PROXY="127.0.0.1,localhost,.test"
export no_proxy="$NO_PROXY"

docker version --format 'Docker {{.Server.Version}}'
docker compose version
"${dc[@]}" config --quiet
started=$SECONDS
"${dc[@]}" build
printf 'Compilación de imágenes: %ss\n\n' "$(( SECONDS - started ))" | tee -a "$summary"
"${dc[@]}" up -d --wait postgres
"${dc[@]}" run --rm --no-deps core python -m alembic upgrade head
"${dc[@]}" run --rm --no-deps core python -m alembic current
source_json="$("${dc[@]}" run --rm --no-deps source-register)"
revision="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["source_revision"])' <<< "$source_json")"
[[ "$revision" =~ ^[0-9a-f]{64}$ ]]
sed -i "s/^DELIVERY_SOURCE_REVISION=.*/DELIVERY_SOURCE_REVISION=$revision/" "$work/settings.env"
printf 'Revisión de fuentes: %s\n\n' "$revision" >> "$summary"

"${dc[@]}" up -d --wait core review-agent generator-api generator-worker preview metrics review-worker proxy
"${dc[@]}" exec -T proxy caddy validate --config /etc/caddy/Caddyfile >/dev/null
for attempt in {1..20}; do
    if "${dc[@]}" exec -T proxy cat /data/caddy/pki/authorities/local/root.crt > "$work/ca.crt"; then break; fi
    sleep 1
done
openssl x509 -in "$work/ca.crt" -noout >/dev/null
"${dc[@]}" exec -T core cat /etc/ssl/certs/ca-certificates.crt > "$work/system-ca.crt"
chmod 644 "$work/system-ca.crt"
"${dc[@]}" up -d --wait delivery-worker
# Reproduce la configuración anterior y luego agrega la CA al almacén que usa OpenSSL.
"${dc[@]}" exec -T delivery-worker python - untrusted < "$rehearsal/probe_tls.py" | tee -a "$summary"
printf '\n' >> "$work/system-ca.crt"
cat "$work/ca.crt" >> "$work/system-ca.crt"
"${dc[@]}" exec -T delivery-worker python - trusted < "$rehearsal/probe_tls.py" | tee -a "$summary"
curl --fail --silent --cacert "$work/ca.crt" https://metrics.test/v1/beacon.js >/dev/null

export REHEARSAL_PASSWORD="$(openssl rand -hex 20)"
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then printf '::add-mask::%s\n' "$REHEARSAL_PASSWORD"; fi
printf '%s\n' "$REHEARSAL_PASSWORD" | "${dc[@]}" exec -T core python -c \
  'from app.infrastructure.database.bootstrap_admin import create_first_admin; import sys; create_first_admin("rehearsal-admin", sys.stdin.readline().strip())'
python3 -m venv "$work/venv"
"$work/venv/bin/pip" --disable-pip-version-check --quiet install -c "$production/constraints.txt" websockets
install -m 755 "$rehearsal/fake_vercel.py" "$work/fake-vercel"
(
    while :; do
        printf 'sample\n'
        docker stats --no-stream --format '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.BlockIO}}'
        sleep 3
    done
) > "$work/stats.txt" &
sampler=$!
"$work/venv/bin/python" "$rehearsal/smoke.py" -- "${dc[@]}" | tee -a "$summary"
