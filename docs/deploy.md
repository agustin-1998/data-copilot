# Deploy

How the online demo runs ([ADR 0012](adr/0012-deployment-ec2-docker-compose-and-vercel.md)):

- One AWS EC2 instance runs `docker-compose.prod.yml`: Caddy (HTTPS), the API with one worker, and Postgres.
- The web app runs on Vercel and the browser calls the API directly.
- Only ports 80 and 443 are open to the internet. The database port is never published.

Secrets live only in the `.env` file on the instance. Never commit them, paste them in a chat or print them in a log.

## 1. Create the instance (AWS console)

1. Pick the region **US East (Ohio), `us-east-2`**, top right. An account on the AWS free plan is tied to one region, and this one got Ohio; other regions need a paid plan.
2. EC2, **Launch instance**:
   - **Name:** `data-copilot`.
   - **Image:** Ubuntu Server 26.04 LTS, architecture **64-bit (Arm)**.
   - **Instance type:** `t4g.small` (2 vCPU, 2 GB). The console picks it once the image is Arm.
   - **Key pair:** create one named `data-copilot` (ED25519, `.pem`). Move the file to `~/.ssh/data-copilot.pem` and run `chmod 400 ~/.ssh/data-copilot.pem`.
   - **Network settings:** create a security group with three rules:
     - SSH (22) from **My IP** only.
     - HTTP (80) from anywhere: Caddy uses it for the certificate and redirects it to HTTPS.
     - HTTPS (443) from anywhere.
   - **Storage:** 20 GiB gp3 (the default 8 GiB is tight for the images, the data and the logs).
3. EC2, **Elastic IPs**: allocate one and associate it with the instance. The hostname below is built from the IP address, so the address must survive a stop and start.
4. The API's hostname is the Elastic IP with dashes, on sslip.io: `3.91.20.10` becomes `3-91-20-10.sslip.io`. sslip.io answers that name with that address, so no domain is needed.

AWS bills every public IPv4 address (about US$3.60 a month). The free plan credits cover it.

## 2. Prepare the server

```bash
ssh -i ~/.ssh/data-copilot.pem ubuntu@<elastic-ip>
```

Updates (Ubuntu installs security updates on its own after this):

```bash
sudo apt update && sudo apt upgrade -y
```

A 2 GB swap file, so a memory peak slows the instance down instead of killing a container:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Docker Engine and the Compose plugin from Docker's own apt repository ([Docker's guide](https://docs.docker.com/engine/install/ubuntu/)):

```bash
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu
```

Log out and in again, so the `docker` group applies. That group is as powerful as root, so `ubuntu` stays the only user on the instance.

## 3. Code and secrets

```bash
git clone https://github.com/agustin-1998/data-copilot.git
cd data-copilot
cp .env.example .env
chmod 600 .env
nano .env
```

Fill in `.env` on the server:

- `POSTGRES_PASSWORD`, `COPILOT_OWNER_PASSWORD`, `COPILOT_READER_PASSWORD`: new values, not the laptop's. Generate each one with `openssl rand -hex 24`.
- `GROQ_API_KEY`, `GEMINI_API_KEY`, and `LANGSMITH_API_KEY` if traces are wanted (`LANGSMITH_TRACING=true`, `LANGSMITH_PROJECT=data-copilot-demo`).
- `API_HOST`: the sslip.io hostname from step 1.
- `WEB_APP_ORIGIN`: the Vercel address from step 5. Until then, leave `http://localhost:3000`.

`DATABASE_HOST` and `DATABASE_PORT` are ignored here: the production Compose file points the API at the `db` container.

## 4. First start

Build the image, create the tables, load the data, then start everything:

```bash
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml run --rm migrate
docker compose -f docker-compose.prod.yml run --rm migrate python -m data_copilot.seed
docker compose -f docker-compose.prod.yml up -d --wait
```

`migrate` is a one-shot service on the same image. Its default command is `alembic upgrade head`, and `up` runs it again before the API starts, so the API always meets the schema its code expects. It is the only service with `COPILOT_OWNER_PASSWORD`, the role that can write: the running API connects only as the read-only role and never holds that password.

Caddy gets the certificate within a minute (`docker compose -f docker-compose.prod.yml logs caddy`, look for "certificate obtained successfully"). Then, from the laptop:

```bash
curl https://<API_HOST>/v1/health
```

It answers `{"status":"ok"}`.

## 5. Web app (Vercel)

1. **Add New, Project**, import `agustin-1998/data-copilot` from GitHub.
2. **Root Directory:** `web`. Vercel finds both `backend` (FastAPI) and `web` (Next.js) and offers the Services preset: choose **Import single project** on `web` instead. The preset becomes Next.js, and pnpm is detected.
3. **Environment variable:** `NEXT_PUBLIC_API_URL` = `https://<API_HOST>`. Next.js copies it into the browser bundle at build time, so changing it needs a new Vercel deployment. It is public anyway, so the Sensitive toggle can stay off.
4. Deploy, and copy the production address (`https://<project>.vercel.app`; Vercel may add a suffix such as `-iota` when the name is taken). Vercel may ask for a two-factor code first.
5. On the server, set `WEB_APP_ORIGIN` in `.env` to that address, without a trailing slash, and recreate the API. Only that address passes CORS: Vercel's preview deployments (one per branch) get other addresses, so they cannot call the API.

```bash
docker compose -f docker-compose.prod.yml up -d --wait
```

## 6. Check it works

- `curl https://<API_HOST>/v1/health` answers 200.
- CORS: a preflight from the Vercel address gets `access-control-allow-origin`, any other origin gets 400:

```bash
curl -s -o /dev/null -D - -X OPTIONS -H "Origin: https://<project>.vercel.app" -H "Access-Control-Request-Method: POST" https://<API_HOST>/v1/questions
```

- One question end to end in the web app, and one expensive question that asks for approval.
- `docker compose -f docker-compose.prod.yml logs api` shows the visitor's real IP address, not Caddy's (`172.30.0.10`).

## Update

```bash
cd data-copilot
git pull
docker compose -f docker-compose.prod.yml up -d --build --wait
```

`--build` builds the new image first, then `migrate` applies any new migration with it, and only then the API starts. Do not run the migrations with `docker compose run` right after `git pull`: `run` does not rebuild an image that exists, so it would run the old code's migrations.

Compose replaces the old API container before `migrate` starts, so the API is down for a few seconds during every update. If a migration fails, `up` stops there and the API stays down. Each migration runs in its own transaction, so the failed one leaves nothing half done (the ones before it stay applied): fix it, or go back to the previous commit (`git checkout <commit>`) and run the same `up` again.

Rolling back the code does not roll back the schema, so a migration must keep the previous code working too (expand first, remove old columns in a later release).

Recreating the API forgets paused questions and today's question counts: both live in memory (ADR 0012).

## Day to day

- **Logs:** `docker compose -f docker-compose.prod.yml logs -f api`. Docker keeps at most 30 MB per container.
- **More questions on a busy day:** set `QUESTIONS_PER_DAY` (and `QUESTIONS_PER_VISITOR_PER_DAY`) in `.env`, then `up -d`. This also resets today's counts.
- **Disk:** `df -h`. After a few updates, `docker image prune` removes old images.
- **Your IP changed:** update the SSH rule in the security group.
- **Backups:** none. The data is a public dataset that the seed rebuilds.
