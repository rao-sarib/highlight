# Migrating the backend from AWS EC2 to Oracle Cloud Always Free

Status: AWS free credits exhausted, EC2 instance terminated. No data to rescue —
the app recreates its own schema on first boot, so this is a clean deploy.

Target: `VM.Standard.A1.Flex` (ARM64), 2 OCPU / 12 GB RAM, Always Free.
Architecture is **unchanged** — Postgres, Redis, Temporal, backend, worker — so
the SRS/thesis description still matches what runs in production.

---

## 0. Why not Render

Checked against Render's own docs, not blog posts:

| Blocker | Render's wording | Effect |
|---|---|---|
| No free Background Worker | "Other service types don't support Free instances" (only Web Services + Static Sites) | `python -m app.temporal.worker` has no free home. That process runs every AI/scrape activity. |
| No free Private Service | same | `temporalio/auto-setup` (gRPC :7233) cannot run |
| Free Postgres self-deletes | "expire 30 days after creation", 14-day grace, then "Render deletes the database (along with all of its data)" | DB gone mid-semester. 1 GB, no backups. |
| Sleep | spins down after "15 minutes without receiving any inbound traffic"; spin-up "takes about one minute" | 60s cold start on every demo |

Temporal Cloud is also not an option: no free tier, $150 credit for 90 days.

---

## 1. Oracle account signup — three things that are irreversible or waste hours

1. **Home region is permanent.** Always Free resources exist *only* in your home
   region and the choice cannot be changed afterwards. Nearest to Pakistan:
   `ap-mumbai-1`, `me-dubai-1`, `me-jeddah-1`, `ap-singapore-1`.
   Tradeoff: Mumbai has the lowest latency but A1 capacity there is the most
   contested — "Out of host capacity" on instance creation is common and is a
   capacity error, not an account error. Dubai/Jeddah are usually easier.
2. **A card is required for identity verification.** Oracle places a small
   temporary authorisation. Always Free resources are not charged.
3. **A1 capacity errors are normal.** If creation fails with "Out of host
   capacity", retry in a different Availability Domain, or retry later. This is
   the single most common reason people give up on the Oracle free tier.

---

## 2. Create the VM

| Setting | Value |
|---|---|
| Shape | `VM.Standard.A1.Flex` |
| OCPUs | 2 |
| Memory | 12 GB |
| Image | **Canonical Ubuntu 24.04 Minimal aarch64** — Oracle offers no non-Minimal 24.04 ARM image. Do not take 26.04: the old EC2 host ran it and had no `docker-compose-plugin` apt package. |
| Boot volume | 50 GB (Always Free allows 200 GB total block storage) |
| Public IP | Assign. Reserve it so it survives instance restarts. |
| SSH key | Download the private key and keep it — it cannot be re-downloaded. |

Confirmed by inspecting the image manifests: every image this stack uses
publishes an `arm64` build — `pgvector/pgvector:pg16`,
`temporalio/auto-setup:1.25.2`, `temporalio/ui:2.34.0`, `redis:alpine`,
`python:3.13-slim`. No image changes needed.

---

## 3. Open port 8000 — there are TWO firewalls

**Layer 1 — OCI Security List** (Oracle console, VCN → Security Lists → Add Ingress Rule):

| Field | Value |
|---|---|
| Source CIDR | `0.0.0.0/0` |
| IP Protocol | TCP |
| Destination Port | `8000` |

`0.0.0.0/0` is required because Netlify does not publish stable egress IPs, so
the proxy origin cannot be allowlisted.

**Layer 2 — the instance's own iptables.** Oracle's Ubuntu images ship with
restrictive rules allowing only SSH. Docker publishes ports through the
`FORWARD` chain rather than `INPUT`, so this does not always bite — test rather
than assume:

```bash
# from your laptop, after the stack is up
curl -v --max-time 10 http://<VM_PUBLIC_IP>:8000/health
```

Only if that times out (filtered, rather than returning an app error):

```bash
# Ubuntu *Minimal* images — which are the only Ubuntu 24.04 ARM images Oracle
# offers — do not ship netfilter-persistent, so install it first.
# Answer "yes" when it asks whether to save current IPv4/IPv6 rules.
sudo apt-get update && sudo apt-get install -y iptables-persistent

sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8000 -j ACCEPT
sudo netfilter-persistent save
```

Do **not** enable `ufw` as well — it conflicts with the pre-installed rules and
with Docker's own chains.

---

## 4. Install Docker (ARM64)

```bash
sudo apt-get update
# nano and cron are listed explicitly because the Ubuntu Minimal image may not
# have them, and you need nano to write .env and cron for the CPU keep-alive.
# Installing a package that is already present is a harmless no-op.
sudo apt-get install -y ca-certificates curl git nano cron
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker
```

Add swap. 12 GB is enough to run the stack, but `pip install` can spike if
`lxml` / `psycopg2-binary` / `bcrypt` fall back to building from source:

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

---

## 5. Clone and configure

```bash
git clone https://github.com/rao-sarib/HIGHLIGHT.git ~/highlight
cd ~/highlight
```

Your current local `.env` contains only these 8 keys:

```
FRONTEND_BASE_URL  GEMINI_API_KEY  OPENAI_API_KEY  PERPLEXITY_API_KEY
SERPER_API_KEY  STRIPE_PUBLISHABLE_KEY  STRIPE_SECRET_KEY  STRIPE_WEBHOOK_SECRET
```

The server `.env` must additionally define the following, or the stack will not
start:

| Key | Why | Value |
|---|---|---|
| `POSTGRES_USER` | compose refuses to interpolate without it | e.g. `highlight` |
| `POSTGRES_PASSWORD` | same | generate a strong one |
| `SECRET_KEY` | app raises `RuntimeError` on startup (`backend/app/main.py:65`) | `python3 -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `ADMIN_USERNAME` | admin seeding | `admin` |
| `ADMIN_PASSWORD` | required on first run, no default | generate a strong one |
| `FRONTEND_BASE_URL` | verify/reset links + Stripe return URL | `https://<your-site>.netlify.app` |
| `FRONTEND_ORIGINS` | CORS allowlist for the Netlify origin | `https://<your-site>.netlify.app` |
| `SERPAPI_API_KEY` | Google AI Overview engine (optional) | blank is fine |
| `GA4_SERVICE_ACCOUNT_FILE` | GA4 charts (optional) | blank is fine |

The GA4 service-account JSON is gitignored and is **not** in the repo. If you
want GA4 charts, copy it up manually:

```bash
scp -i <key.pem> backend/highlight-ai-seo-*.json ubuntu@<VM_IP>:~/highlight/backend/
```

Generate fresh secrets. Do not reuse the EC2 values.

---

## 6. Deploy

```bash
cd ~/highlight
docker compose -f docker-compose.oracle.yml up -d --build
```

Expect the first build to take **10–25 minutes** on 2 ARM OCPUs.

```bash
docker compose -f docker-compose.oracle.yml ps
docker compose -f docker-compose.oracle.yml logs -f backend
curl -fsS http://localhost:8000/health
```

The backend creates the pgvector extension and every table on first startup
(`backend/app/main.py:75-81`), so there is no migration step.

The Temporal UI has no authentication, so its port is bound to loopback. Reach
it through a tunnel rather than publishing it:

```bash
ssh -i <key.pem> -L 8088:localhost:8088 ubuntu@<VM_IP>
# then open http://localhost:8088
```

---

## 7. Point the frontend at the new box

Three tracked files still contain the dead EC2 IP `15.207.143.143`:

| File | Line | Change |
|---|---|---|
| `netlify.toml` | 24 | `to = "http://<NEW_IP>:8000/api/:splat"` |
| `netlify.toml` | 8 | comment: Elastic IP → Oracle public IP |
| `frontend/vercel.json` | 8 | `"destination": "http://<NEW_IP>:8000/api/:path*"` |

Also update the hosting sentences in `README.md:109`, `README.md:132` and
`RELEASE_NOTES.md:48-49`, which still say AWS EC2.

Netlify proxies server-side, so the browser↔Netlify leg stays HTTPS and there is
no mixed-content error. The **Netlify↔Oracle leg is plaintext HTTP** — the same
limitation already recorded at `RELEASE_NOTES.md:64`. To close it: point a free
DuckDNS subdomain at the VM, publish port 443, and put the existing `Caddyfile`
in front with that hostname; Caddy fetches a Let's Encrypt certificate
automatically.

### 7a. Close the plaintext leg (HTTPS to the backend)

**Applied on 2026-12-11.** The API is served at
`https://highlight-api.duckdns.org` with a Let's Encrypt certificate that Caddy
renews automatically, and both proxies point at that hostname rather than the
IP. The steps below are kept as the record of how it was done, and for
rebuilding the box from scratch.

Rolled out in two phases to avoid downtime: Caddy was started first with the
backend's `8000` mapping still in place, so the certificate could be issued and
verified while the old path kept serving. Only after the proxies were switched
was the real override applied, which removes `8000`.

1. Create a DNS name for the API box (e.g. `highlight-api.duckdns.org`) with an
   A record pointing at the VM's public IP.
2. Open **80 and 443** in the OCI Security List and in iptables (same two layers
   as §3). Port 80 is needed for the Let's Encrypt HTTP challenge.
3. Add `API_DOMAIN=highlight-api.duckdns.org` to `.env`.
4. Start with the override (Docker Compose 2.24+):
   ```bash
   docker compose -f docker-compose.oracle-app.yml -f docker-compose.oracle-tls.yml up -d --build
   curl -fsS https://highlight-api.duckdns.org/health
   ```
5. Point the frontend proxies at HTTPS and redeploy the frontend:
   `frontend/vercel.json` → `"destination": "https://<API_DOMAIN>/api/:path*"`,
   `netlify.toml` → `to = "https://<API_DOMAIN>/api/:splat"`.
6. Only after the proxied site works: **remove port 8000** from the Security
   List and iptables. The override already stops Docker publishing it.

### 7b. Auth settings for a shared deployment

| Variable | Production value | Why |
|---|---|---|
| `AUTH_DEV_LINKS` | `false` (default) | `true` returns password-reset links in API responses — local development only. |
| `SIGNUP_VERIFY_LINK_FALLBACK` | `true` until SMTP works, then `false` | Shows the verification link to the person who just signed up when email can't be sent. |
| `AUTH_RATE_*` | defaults | In-memory limits; valid while the API runs as one process. |

---

## 8. Verify end to end

```bash
curl -fsS http://<VM_IP>:8000/health                  # direct
curl -fsS https://<site>.netlify.app/api/v1/health    # through the proxy
```

Then in the UI: register → verify email → create a project → run a Content
Generation job. That last step exercises Temporal end to end:
API → workflow → worker → database.

---

## 9. Keeping the instance alive — this is the real risk

Oracle's documented policy:

> "Idle Always Free compute instances may be reclaimed by Oracle. Oracle will
> deem virtual machine and bare metal compute instances as idle if, during a
> **7-day period**, the following are true:
> - CPU utilization for the 95th percentile is less than 20%
> - Network utilization is less than 20%
> - Memory utilization is less than 20% *(applies to A1 shapes only)*"

A demo app nobody visits for a week matches this profile exactly. The docs do
not state whether a reclaimed instance can be recovered — assume it cannot.

The wording is "the following **are** true", which reads as all three
conjunctively, so failing any one condition should be enough. The page does not
state AND vs OR explicitly, so treat the below as mitigation, not guarantee.

### Which condition to fail, and why

| Condition | Can you realistically fail it? |
|---|---|
| Memory < 20% | **Yes — easiest.** 20% of 12 GB is ~2.3 GB resident. Costs nothing to hold. |
| CPU p95 < 20% | Yes, but it means burning CPU for no useful reason. |
| Network < 20% | **No.** 20% of a 2 Gbps VNIC is ~400 Mbps sustained. Nothing you do will reach that, so this condition is effectively always true. Uptime pings do **not** help here. |

So: **memory is the defence, CPU is the backup, network is a lost cause.**

### Mitigation 1 — memory ballast (enabled by default)

`docker-compose.oracle.yml` includes a `keepalive` service running
[`scripts/keepalive_ballast.py`](../scripts/keepalive_ballast.py). It reads the
host's real memory from `/proc/meminfo` (a container sees the host's figures,
which is exactly what Oracle measures), allocates whatever is needed to reach
`KEEPALIVE_TARGET_PCT`, touches every page so it is genuinely resident, and
re-touches periodically so the kernel never swaps it out.

On a 12 GB shape with the stack running, the default target of 35% allocates
about 2.2 GB and holds the host at 35% — comfortably clear of the 20% line.

Two things that would otherwise catch you out, both handled:

- **Linux page cache counts as "available", not "used".** Caching will not save
  you. Only anonymous memory counts, which is what the ballast allocates.
- **Swap would quietly undo it.** If the ballast gets paged out to the swapfile,
  resident memory drops back down. The re-touch loop prevents that.

Tune or disable it:

```bash
# more headroom
KEEPALIVE_TARGET_PCT=45 docker compose -f docker-compose.oracle.yml up -d keepalive

# turn it off entirely (e.g. after moving off Oracle)
docker compose -f docker-compose.oracle.yml stop keepalive
```

Do not set the target below ~25%. At 15% it allocates almost nothing and the
host lands below Oracle's threshold, which defeats the point.

### Mitigation 2 — CPU heartbeat (optional backup)

Only worth adding if you want a second line of defence, since the ballast alone
should satisfy the rule. [`scripts/keepalive_cpu.sh`](../scripts/keepalive_cpu.sh)
busy-loops one core for 90 seconds. Run it every 15 minutes — a 10% duty cycle,
which reads as roughly 50% CPU on a 2-OCPU shape while it runs and pushes the
95th percentile clear of 20%.

```bash
chmod +x ~/highlight/scripts/keepalive_cpu.sh
crontab -e
# add:
*/15 * * * * /home/ubuntu/highlight/scripts/keepalive_cpu.sh 90 >/dev/null 2>&1
```

Be honest with yourself about this one: it computes nothing and exists purely to
move a metric.

### What NOT to do

**Do not cron your own refresh workflow for this purpose.** It generates real
CPU and network, but every run spends OpenAI / Serper / Perplexity credits. You
would be paying API money to avoid paying hosting money. Run it on a schedule
because the product needs it, not as a keep-alive.

### Verify it is working

[`scripts/oracle_idle_check.sh`](../scripts/oracle_idle_check.sh) prints what
Oracle sees and tells you pass or fail:

```bash
chmod +x ~/highlight/scripts/oracle_idle_check.sh
./scripts/oracle_idle_check.sh
```

Expect `MEMORY ... PASS`. Check it once after deploying and again a day later.

### Monitoring (separate concern)

A free uptime monitor hitting `/health` every 5 minutes will not help with the
idle rule, but it tells you within minutes if the box dies — which, given there
are no backups, is worth having.

---

## 10. When Oracle cuts it again — the exit plan

This is a $0 deployment, not a permanent one. Oracle reduced Always Free A1 from
4 OCPU / 24 GB to 2 OCPU / 12 GB on **2026-06-15 with no public announcement**,
and their documentation promises only that resources are free "for the life of
the account" — not indefinitely.

Because the compose file is self-contained, the exit is cheap. Any VPS with
≥4 GB RAM and Docker runs it unchanged:

```bash
git clone … && cp .env … && docker compose -f docker-compose.oracle.yml up -d --build
# then change the IP in netlify.toml:24 and frontend/vercel.json:8
```

Budget roughly 30 minutes and one IP change. A ~$4–5/month VPS removes the
reclamation clause entirely and is the only genuinely durable option.
