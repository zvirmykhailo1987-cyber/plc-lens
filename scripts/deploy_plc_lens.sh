#!/usr/bin/env bash
# Deploy (or redeploy) the plc-lens review console to a VPS behind Traefik (Coolify proxy).
#
#   DEPLOY_IP=<server ip> DEPLOY_KEY=~/.ssh/<key> scripts/deploy_plc_lens.sh          # real deploy
#   DRY_RUN=1 scripts/deploy_plc_lens.sh                                                # nothing leaves this machine
#
# The image is built ONLY from `git archive HEAD` (no untracked file can ship). It touches one image name
# (plclens:<sha>, plclens:current) and one container (plclens-web). No secret is sent: the console replays the
# committed model answers (PLCLENS_REPLAY_ONLY=1 is baked into the image), so the demo needs no Ollama, no API key
# and costs $0. Reviews and uploads live in a tmpfs and vanish on restart.
#
# Limits: non-root (uid 65534), read-only root file system, /tmp as a 64 MB noexec tmpfs, all capabilities dropped,
# no-new-privileges, 512 MB memory with no swap, 1 CPU, 128 processes, rotated logs, noindex header.
#
# DRY_RUN=1: builds the image locally from the same archive, runs the container smoke test on it with the same
# limits, prints the remote script with its values and checks its syntax. No ssh, no scp, no remote change.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DRY_RUN="${DRY_RUN:-0}"
IP="${DEPLOY_IP:-}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/id_ed25519}"
if [ "$DRY_RUN" != "1" ] && [ -z "$IP" ]; then echo "set DEPLOY_IP (or DRY_RUN=1)" >&2; exit 2; fi
HOST="${DEPLOY_HOST:-plc-lens-demo.${IP:-0.0.0.0}.sslip.io}"
SHA="$(git -C "$REPO" rev-parse --short=12 HEAD)"
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]; then
  echo "note: uncommitted changes are NOT deployed; the image is built from HEAD ($SHA)" >&2
fi
TAR="$(mktemp -u "${TMPDIR:-/tmp}/plclens-XXXX").tar"
git -C "$REPO" archive --format=tar HEAD -o "$TAR"
trap 'rm -f "$TAR"' EXIT

remote_script() {
cat <<REMOTE
set -euo pipefail
umask 077
SHA=$SHA
HOST=$HOST
B=/opt/demo-build/plclens
rm -rf "\$B" && mkdir -p "\$B" && tar -xf /tmp/plclens-\$SHA.tar -C "\$B" && rm -f /tmp/plclens-\$SHA.tar
docker build -q -t plclens:\$SHA "\$B" >/dev/null
docker tag plclens:\$SHA plclens:current
rm -rf "\$B"
PROXY_IP=\$(docker inspect -f '{{(index .NetworkSettings.Networks "coolify").IPAddress}}' coolify-proxy)
[ -n "\$PROXY_IP" ] || { echo "cannot find the proxy IP" >&2; exit 1; }
docker rm -f plclens-web >/dev/null 2>&1 || true
docker run -d --name plclens-web --restart unless-stopped --network coolify \\
  --user 65534:65534 -e FORWARDED_ALLOW_IPS=\$PROXY_IP \\
  --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m \\
  --memory 512m --memory-swap 512m --cpus 1 --pids-limit 128 \\
  --security-opt no-new-privileges:true --cap-drop ALL \\
  --log-opt max-size=10m --log-opt max-file=3 \\
  -l traefik.enable=true -l traefik.docker.network=coolify \\
  -l "traefik.http.routers.plclens-http.entrypoints=http" \\
  -l "traefik.http.routers.plclens-http.rule=Host(\\\`\$HOST\\\`)" \\
  -l "traefik.http.routers.plclens-http.middlewares=plclens-redirect" \\
  -l "traefik.http.middlewares.plclens-redirect.redirectscheme.scheme=https" \\
  -l "traefik.http.middlewares.plclens-redirect.redirectscheme.permanent=true" \\
  -l "traefik.http.routers.plclens.entrypoints=https" \\
  -l "traefik.http.routers.plclens.rule=Host(\\\`\$HOST\\\`)" \\
  -l "traefik.http.routers.plclens.tls=true" \\
  -l "traefik.http.routers.plclens.tls.certresolver=letsencrypt" \\
  -l "traefik.http.routers.plclens.middlewares=plclens-hdr" \\
  -l "traefik.http.middlewares.plclens-hdr.headers.customresponseheaders.X-Robots-Tag=noindex, nofollow" \\
  -l "traefik.http.routers.plclens.service=plclens" \\
  -l "traefik.http.services.plclens.loadbalancer.server.port=8077" \\
  plclens:current >/dev/null
for i in \$(seq 1 40); do
  s=\$(docker inspect -f '{{.State.Health.Status}}' plclens-web 2>/dev/null || echo starting)
  [ "\$s" = healthy ] && break
  [ "\$s" = unhealthy ] && { docker logs plclens-web | tail -20; exit 1; }
  sleep 2
done
[ "\$(docker inspect -f '{{.State.Health.Status}}' plclens-web)" = healthy ] || { echo "not healthy" >&2; exit 1; }
docker images plclens --format '{{.Tag}}' | grep -v -x -e current -e "\$SHA" | xargs -r -I{} docker rmi "plclens:{}" >/dev/null 2>&1 || true
echo "deployed plclens:\$SHA (healthy)"
REMOTE
}

if [ "$DRY_RUN" = "1" ]; then
  echo "DRY RUN: nothing is sent to any server"
  echo "archive: $(tar -tf "$TAR" | wc -l | tr -d ' ') files from $REPO @ $SHA"
  B="$(mktemp -d)"; tar -xf "$TAR" -C "$B"
  docker build -q -t "plclens:dry-$SHA" "$B" >/dev/null
  echo "built plclens:dry-$SHA from the archive"
  "$REPO/scripts/smoke_container.sh" "plclens:dry-$SHA"
  docker rmi "plclens:dry-$SHA" >/dev/null
  rm -rf "$B"
  remote_script | bash -n && echo "remote script: syntax ok"
  echo "----- remote script that would run on the server -----"
  remote_script
  echo "------------------------------------------------------"
  echo "would then check https://$HOST/healthz"
  exit 0
fi

rssh() { ssh -i "$KEY" -o BatchMode=yes "root@$IP" "$@"; }
scp -q -i "$KEY" -o BatchMode=yes "$TAR" "root@$IP:/tmp/plclens-$SHA.tar"
remote_script | rssh bash -s
for _ in $(seq 1 30); do curl -fsS "https://$HOST/healthz" >/dev/null 2>&1 && break; sleep 2; done
curl -fsS "https://$HOST/healthz" && echo && echo "live: https://$HOST"
