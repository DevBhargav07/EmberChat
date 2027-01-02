# Run EmberChat on AWS with Amplify

This document explains how to put the whole EmberChat application on AWS.
It covers the first setup, the files to change, the environment variables, how
to update the app, and how to check that every part works.

Read `docs/CI-CD.md` for the test pipeline and `docs/LOGGING.md` for log fields.
This file is about AWS only.

---

## 1. What runs where

EmberChat has two parts and they deploy in two different ways:

- **Frontend** (React + Vite, static files): hosted by **AWS Amplify**.
- **Backend** (FastAPI + WebSocket, long-running Python process): runs in a
  container on **Amazon ECS Fargate** behind an **Application Load Balancer**
  (ALB).

| Part | AWS service | Why |
| --- | --- | --- |
| Frontend (`frontend/`) | AWS Amplify hosting | Static site with HTTPS, CDN, Git builds, SPA fallback. |
| Backend image | Amazon ECR | Stores the Docker image from the repo `Dockerfile`. |
| Backend process | Amazon ECS Fargate + ALB | The app opens WebSockets and keeps a process alive. Fargate and ALB support this. |
| Database | Amazon RDS for PostgreSQL | The app uses PostgreSQL in production. |
| Cache (optional) | Amazon ElastiCache for Redis / Valkey | Optional message cache. The app works with no cache. |
| Email (password reset) | Amazon SES SMTP | Sends reset links through the app's existing SMTP code. |
| Logs and alarms | Amazon CloudWatch | Container logs and alarms. |
| Secrets | AWS Secrets Manager | Database URL, `SECRET_KEY`, SMTP password. |
| DNS and certificate | Route 53 + ACM | Custom domains and HTTPS for the API. |
| CI/CD (optional) | GitHub Actions + AWS OIDC | Build and deploy from `main`/`dev-1`. |

### What you do **not** need

- **Amplify backend (managed Postgres, sign-in, Data API):** not used. EmberChat
  has its own FastAPI API, its own users/JWT sign-in, and its own PostgreSQL.
  Do **not** add a `"backend"` block to `amplify.jsonc`.
- **AWS App Runner:** do not use it here. App Runner has no native WebSocket
  support and this app needs `/chat/ws`.
- **Cognito:** not used. The app has its own JWT login, Argon2 password hashes
  and permission checks.
- **Vercel files:** `vercel.json` and `api/index.py` are for Vercel only. AWS
  does not read them. Do not set the `VERCEL` environment variable in AWS;
  the backend uses it to switch to serverless mode (no connection pool, no
  message purge loop). In ECS that mode is wrong.

### Target layout

```text
Browser
  |
  |-- https://app.example.com  -->  AWS Amplify (static React build: index.html, JS, CSS)
  |
  |-- https://api.example.com  -->  ALB (HTTPS 443, ACM cert)
                                      |
                                      v
                                 ECS Fargate service (uvicorn, port 8000)
                                      |-- RDS PostgreSQL (5432, private)
                                      |-- ElastiCache Redis (6379, optional)
                                      |-- SES SMTP (587) for reset emails
                                      `-- CloudWatch Logs (JSON lines)
```

Keep the backend at **one ECS task**. The WebSocket connection list
(`ConnectionManager` in `backend/app/chat_manager.py`) lives inside the process.
If you run two tasks, a message sent on task A reaches the database, but a user
who is connected to task B does not get the real-time frame. See section 14
for how to scale later.

---

## 2. Before you start (checklist)

- [ ] AWS account with multi-factor authentication on the root user.
- [ ] An IAM user or role for daily work with administrator access (do not use
      the root user for setup commands).
- [ ] AWS CLI v2 installed and configured (`aws configure`).
- [ ] One AWS Region selected, for example `ap-south-1` (Mumbai) or the Region
      nearest to your users. Put ECS, ALB, RDS, ECR, Secrets Manager and SES
      in the same Region. The ACM certificate for the ALB must be in the same
      Region as the ALB.
- [ ] A budget alert in AWS Budgets. Choose a small monthly amount (for
      example 20 USD) and an email address. ECS, ALB and RDS cost money while
      they run, even with no users.
- [ ] A domain name (recommended). You can start with the Amplify URL and the
      ALB URL first and add a domain later.
- [ ] Node.js 18+ and Docker on your computer, only if you build the image
      locally. Amplify builds the frontend in AWS.

Example placeholders used below:

- `<REGION>` — for example `ap-south-1`
- `<ACCOUNT_ID>` — 12-digit AWS account ID
- `<API_DOMAIN>` — `api.example.com`
- `<APP_DOMAIN>` — `app.example.com`

---

## 3. Step 1 — Database (Amazon RDS for PostgreSQL)

1. Open **RDS** in the Region you picked.
2. **Create database** -> **PostgreSQL** (PostgreSQL 16 or newer).
3. Template: choose the smallest one that fits your budget (for an individual,
   a single small instance such as `db.t4g.micro` is enough).
4. **Deployment:** Single-AZ for personal use. Multi-AZ costs twice as much.
5. **Connectivity:**
   - **Public access:** No. The database must stay private.
   - **VPC security group:** create a new group `emberchat-rds-sg`.
   - **Inbound rule:** PostgreSQL (5432) from the ECS task security group
     `emberchat-ecs-sg` only (not from `0.0.0.0/0`).
6. **Database name:** `emberchat`. Note the username and password. Let RDS
   manage the password in Secrets Manager if the console offers it.
7. **Storage:** 20 GB gp3 is enough to start. Turn **Automatic backups** on
   (`7` days is a good start).
8. Wait until the status is **Available**. Copy the **Endpoint** and the port
   (5432).

Connection string for the backend:

```text
postgresql+asyncpg://<DB_USER>:<URL_ENCODED_PASSWORD>@<RDS_ENDPOINT>:5432/emberchat
```

Notes:

- Keep the scheme `postgresql+asyncpg://`. The app needs it for async SQLAlchemy.
- If the password contains `@`, `:`, `/`, `#`, `%` or space, URL-encode it
  (for example `@` becomes `%40`). A password with only letters and numbers
  avoids this problem.
- `backend/app/database.py` turns on TLS automatically for non-local database
  hosts. You do not need to add `?ssl=...` to the URL.
- `DATABASE_POOL_SIZE` defaults to `10` with `5` overflow. On a very small RDS
  instance set `DATABASE_POOL_SIZE=5` (one ECS task). Keep `DATABASE_POOL_SIZE`
  above `0` on ECS so the app reuses connections. `0` gives `NullPool`, which
  is for serverless only.

### Create the schema

- The app runs `Base.metadata.create_all` and seeds default groups/permissions
  on startup (`backend/app/main.py` lifespan). That creates missing tables.
- Still run Alembic migrations on every deploy that has a migration, **before**
  the new app revision starts. See section 8 for the one-off ECS task.

### Make your first account a superuser

Registration always creates a normal user. To create the first superuser, sign
up normally in the app, then connect to RDS (for example with a one-off ECS
task or an EC2 bastion in the same VPC) and run:

```sql
UPDATE users SET is_superuser = TRUE WHERE email = 'you@example.com';
```

See `docs/DATA-MODEL.md` for the data model.

---

## 4. Step 2 — Cache (optional: Amazon ElastiCache)

The Redis cache is optional (`backend/app/cache.py`). With no `REDIS_URL`:

- every read goes to PostgreSQL and results are still correct;
- the app starts with `redis_cache: "off"` in the startup log;
- you save the monthly ElastiCache cost.

If you run it for your learning goal:

1. Create **ElastiCache** -> **Redis OSS** or **Valkey**, smallest node, in the
   same VPC. Single node is fine for personal use.
2. Security group: allow TCP `6379` from `emberchat-ecs-sg` only.
3. No public access.
4. If you keep in-transit encryption off, the URL is:

   ```text
   redis://<ELASTICACHE_ENDPOINT>:6379/0
   ```

   If you turn encryption on, use `rediss://` instead.
5. Set `REDIS_URL` on the ECS task (section 5). Leave it empty if you skip this.

Remember: Redis here is only a message cache. It does **not** share WebSocket
connections between ECS tasks.

---

## 5. Step 3 — Email (Amazon SES SMTP)

Password reset emails use the app's SMTP code (`backend/app/services/mail.py`):
`SMTP_HOST` and `MAIL_FROM` turn sending on. Use Amazon SES as your SMTP
server.

1. Open **Amazon SES** in the same Region.
2. **Verified identities:** verify your domain (easy if the domain is in
   Route 53: SES adds the DNS records for you) or verify one email address.
3. New SES accounts are in the **sandbox**. In the sandbox you can send only to
   verified addresses. Request production access in SES before real users use
   the app.
4. **SMTP settings** -> **Create SMTP credentials**. SES creates an IAM user
   with `ses:SendRawEmail` and gives you a username and password. These are the
   SMTP credentials, **not** your normal AWS access key and secret.
5. Fill these values on the ECS task (section 5):

   | Name | Value |
   | --- | --- |
   | `SMTP_HOST` | `email-smtp.<REGION>.amazonaws.com` |
   | `SMTP_PORT` | `587` |
   | `SMTP_USE_TLS` | `true` |
   | `SMTP_USERNAME` | SES SMTP username |
   | `SMTP_PASSWORD` | SES SMTP password (put it in Secrets Manager) |
   | `MAIL_FROM` | a verified sender, for example `no-reply@example.com` |
   | `FRONTEND_URL` | public frontend URL, for example `https://app.example.com` |
   | `EXPOSE_PASSWORD_RESET_LINK` | `false` in production |

6. The code uses STARTTLS on port `587` and `SMTP_SSL` on port `465`. Both
   ports work with SES. Keep `587` with `SMTP_USE_TLS=true`.
7. The reset link is built from `FRONTEND_URL`. If it points to `localhost`,
   `FRONTEND_URL` is still the default value.

`EXPOSE_PASSWORD_RESET_LINK` must stay `false`. When it is `true`, the API
returns the reset link in the response instead of sending it.

---

## 6. Step 4 — Backend image (Amazon ECR)

The repo `Dockerfile` builds the FastAPI backend from the repository root. It
runs as a non-root user, listens on port `8000`, and has a health check on
`/chat/health`.

Create the repository once:

```bash
aws ecr create-repository \
  --repository-name emberchat-api \
  --region <REGION>
```

Build and push:

```bash
aws ecr get-login-password --region <REGION> | \
  docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com

docker build -t emberchat-api .

docker tag emberchat-api:latest \
  <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/emberchat-api:latest

docker push <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/emberchat-api:latest
```

For real releases, use a version tag instead of `latest`, for example
`emberchat-api:2027-01-01` or the Git commit SHA. It makes rollback simple
(section 11).

---

## 7. Step 5 — Environment variables and secrets

### Backend (ECS task)

These names come from `backend/app/config.py`. Set them on the ECS task
definition (section 8). Do not put them in the frontend build.

| Name | Required | Example / notes |
| --- | --- | --- |
| `DATABASE_URL` | yes | `postgresql+asyncpg://user:pass@<RDS_ENDPOINT>:5432/emberchat`. **Secret.** |
| `SECRET_KEY` | yes | `openssl rand -hex 32`. At least 32 bytes. **Secret.** Changing it logs out every user. |
| `CORS_ORIGINS` | yes | `https://app.example.com,https://main.<id>.amplifyapp.com`. Comma-separated origins, no trailing slash. Used for HTTP CORS **and** the WebSocket Origin check. |
| `FRONTEND_URL` | yes | `https://app.example.com`. Used inside password reset emails. |
| `REDIS_URL` | no | `redis://<endpoint>:6379/0`. Leave empty to turn the cache off. |
| `DATABASE_POOL_SIZE` | no | Default `10`. Use `5` on a small RDS instance. |
| `DATABASE_MAX_OVERFLOW` | no | Default `5`. |
| `SMTP_HOST` | for email | `email-smtp.<REGION>.amazonaws.com` |
| `SMTP_PORT` | no | Default `587`. |
| `SMTP_USE_TLS` | no | Default `true`. |
| `SMTP_USERNAME` | for email | SES SMTP username. |
| `SMTP_PASSWORD` | for email | SES SMTP password. **Secret.** |
| `MAIL_FROM` | for email | Verified sender address. |
| `PASSWORD_RESET_EXPIRE_MINUTES` | no | Default `30`. |
| `EXPOSE_PASSWORD_RESET_LINK` | yes | `false` in production. |
| `LOG_LEVEL` | no | `INFO`. |
| `LOG_FORMAT` | no | `json` (so CloudWatch Logs Insights can read fields). |
| `LOG_TO_FILE` | no | `0` in containers. Logs go to stdout and CloudWatch. |
| `SLOW_QUERY_MS`, `SLOW_REQUEST_MS`, `SQL_QUERY_WARN_COUNT` | no | Defaults `200`, `1000`, `10`. |

Do **not** set `VERCEL`. Do **not** disable SSL for RDS in the code.

### Where to keep secrets

Use **AWS Secrets Manager**:

- `emberchat/database-url` — plaintext value: the full `DATABASE_URL`.
- `emberchat/secret-key` — plaintext value: `openssl rand -hex 32`.
- `emberchat/smtp-password` — plaintext value: SES SMTP password.

Then use the ECS task definition `secrets` block (section 8). ECS injects the
secret as an environment variable at task start. You can also use SSM Parameter
Store `SecureString` with the same `valueFrom` pattern.

If you store a secret as a key/value JSON secret, use
`arn:aws:secretsmanager:...:secret:name:key::` with the JSON key at the end.

The ECS **task execution role** needs permission to read these secrets and
decrypt the KMS key. The managed policy `AmazonECSTaskExecutionRolePolicy`
covers ECR image pull and CloudWatch Logs; add a small policy for
`secretsmanager:GetSecretValue` (and `kms:Decrypt` if you use a customer KMS
key).

### Frontend (Amplify build variables)

Vite puts every variable that starts with `VITE_` into the JavaScript bundle.
That is public code. **Never** put `SECRET_KEY`, database details, SMTP details
or any other secret in a `VITE_` variable.

| Name | Example | Notes |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `https://api.example.com` | Base URL of the FastAPI backend. No trailing slash. The WebSocket URL is made from this value (`https` becomes `wss`). If it is missing, the frontend falls back to `http://127.0.0.1:8000` and login fails in production. |

Set this variable **before** the build. Vite bakes it into the files at build
time, so changing the value needs a new frontend deployment.

---

## 8. Step 6 — ECS Fargate service and ALB

### 8.1 Security groups

Create two security groups in the same VPC:

| Group | Used by | Inbound | Outbound |
| --- | --- | --- | --- |
| `emberchat-alb-sg` | ALB | TCP `443` from `0.0.0.0/0` (and TCP `80` if you redirect HTTP) | TCP `8000` to `emberchat-ecs-sg` |
| `emberchat-ecs-sg` | Fargate tasks | TCP `8000` from `emberchat-alb-sg` only | TCP `5432` to `emberchat-rds-sg`; TCP `6379` to the cache security group if you use it; TCP `443` and TCP `587` outbound to the internet (ECR, SES, CloudWatch) |
| `emberchat-rds-sg` | RDS | TCP `5432` from `emberchat-ecs-sg` only | none |

### 8.2 Network choice for Fargate (two options)

- **Simple and cheap (recommended for an individual):** put the Fargate task in
  a public subnet with **public IP enabled** (`assignPublicIp=ENABLED`). Its
  security group accepts traffic on port `8000` only from the ALB security
  group. This gives outbound access to ECR, SES and CloudWatch without a NAT
  gateway (a NAT gateway has a fixed monthly cost). RDS still stays private.
- **Stricter:** put tasks in private subnets, add a NAT gateway for outbound
  access, and set `assignPublicIp=DISABLED`. Costs more.

### 8.3 Application Load Balancer

1. Create an **Application Load Balancer**, internet-facing, in two public
   subnets.
2. Security group: `emberchat-alb-sg`.
3. Listener `80` (HTTP): redirect to `443` (HTTPS).
4. Listener `443` (HTTPS): attach an **ACM certificate** for `<API_DOMAIN>`
   (create it in the same Region as the ALB). For a first test you can use the
   ALB DNS name over HTTP, but use HTTPS before real use.
5. Target group:
   - Target type: **IP addresses** (required for Fargate `awsvpc`).
   - Protocol HTTP, port `8000`.
   - Health check path: `/chat/health` (`backend/app/routers/chat.py`).
   - Success code `200`.
   - Healthy threshold `2`, interval `30s` is fine.
6. **Idle timeout:** set `120` seconds. The app heartbeat is sent every `25`
   seconds (`frontend/src/hooks/useChatSocket.js`) and the server closes a
   socket after `90` seconds without a frame. The default 60 seconds also
   works because of the heartbeat, but 120 gives more room.
7. WebSockets work on ALB with no extra switch. Do not put a proxy in front
   that strips the `Upgrade` header.

### 8.4 Task definition (example JSON)

Save this as `task-definition.json` on your computer and replace the
placeholders. Run:

```bash
aws ecs register-task-definition \
  --cli-input-json file://task-definition.json \
  --region <REGION>
```

```json
{
  "family": "emberchat-api",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "512",
  "memory": "1024",
  "executionRoleArn": "arn:aws:iam::<ACCOUNT_ID>:role/ecsTaskExecutionRole",
  "taskRoleArn": "arn:aws:iam::<ACCOUNT_ID>:role/emberchatTaskRole",
  "runtimePlatform": {
    "cpuArchitecture": "X86_64",
    "operatingSystemFamily": "LINUX"
  },
  "containerDefinitions": [
    {
      "name": "api",
      "image": "<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/emberchat-api:latest",
      "essential": true,
      "portMappings": [
        { "containerPort": 8000, "protocol": "tcp" }
      ],
      "environment": [
        { "name": "CORS_ORIGINS", "value": "https://<APP_DOMAIN>" },
        { "name": "FRONTEND_URL", "value": "https://<APP_DOMAIN>" },
        { "name": "EXPOSE_PASSWORD_RESET_LINK", "value": "false" },
        { "name": "DATABASE_POOL_SIZE", "value": "5" },
        { "name": "LOG_LEVEL", "value": "INFO" },
        { "name": "LOG_FORMAT", "value": "json" },
        { "name": "LOG_TO_FILE", "value": "0" },
        { "name": "SMTP_HOST", "value": "email-smtp.<REGION>.amazonaws.com" },
        { "name": "SMTP_PORT", "value": "587" },
        { "name": "SMTP_USE_TLS", "value": "true" },
        { "name": "SMTP_USERNAME", "value": "<SES_SMTP_USERNAME>" },
        { "name": "MAIL_FROM", "value": "no-reply@<YOUR_DOMAIN>" }
      ],
      "secrets": [
        {
          "name": "DATABASE_URL",
          "valueFrom": "arn:aws:secretsmanager:<REGION>:<ACCOUNT_ID>:secret:emberchat/database-url"
        },
        {
          "name": "SECRET_KEY",
          "valueFrom": "arn:aws:secretsmanager:<REGION>:<ACCOUNT_ID>:secret:emberchat/secret-key"
        },
        {
          "name": "SMTP_PASSWORD",
          "valueFrom": "arn:aws:secretsmanager:<REGION>:<ACCOUNT_ID>:secret:emberchat/smtp-password"
        }
      ],
      "logConfiguration": {
        "logDriver": "awslogs",
        "options": {
          "awslogs-group": "/ecs/emberchat-api",
          "awslogs-region": "<REGION>",
          "awslogs-stream-prefix": "api"
        }
      }
    }
  ]
}
```

Create the log group first in CloudWatch Logs: `/ecs/emberchat-api`.

Create the `emberchatTaskRole` role with no extra permissions unless you add
AWS SDK calls later. The `ecsTaskExecutionRole` is the role that pulls the
image, writes logs and reads secrets.

### 8.5 ECS cluster and service

1. Create an ECS cluster (for example `emberchat`), type **AWS Fargate**.
2. Create a service:
   - Task definition: `emberchat-api` (latest revision).
   - Desired tasks: **`1`** (important — see section 14).
   - Networking: the public or private subnets from 8.2 and security group
     `emberchat-ecs-sg`.
   - Load balancer: the ALB, target group from 8.3, container `api:8000`.
   - Deployment circuit breaker: **on**, with **rollback on failure**.
3. Wait until the service is **Running** and the target is **Healthy**. The
   first start runs `create_all` and seeds default groups/permissions.

### 8.6 Run database migrations on ECS

Run this before the service update when new migration files are in the image.
It starts a one-off task with the same task definition and changes only the
command:

```bash
aws ecs run-task \
  --cluster emberchat \
  --launch-type FARGATE \
  --task-definition emberchat-api \
  --region <REGION> \
  --network-configuration "awsvpcConfiguration={subnets=[<SUBNET_A>,<SUBNET_B>],securityGroups=[<ECS_SG_ID>],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"api","command":["alembic","upgrade","head"]}]}'
```

Wait for the task to stop and check its exit code in the ECS console and its
output in `/ecs/emberchat-api` logs. If the migrations run before the first
service start, the tables are ready before traffic arrives.

---

## 9. Step 7 — Frontend on AWS Amplify

The repo already has `frontend/amplify.jsonc`:

```jsonc
{
  "name": "emberchat",
  "deploy": {
    "install": "npm ci",
    "build": "npm run build",
    "output_directory": "dist"
  },
  "spa_fallback": "/index.html"
}
```

There are two ways to host this frontend on Amplify. Pick the one that matches
your Amplify setup. Both host the same Vite build.

### 9A. New AWS Amplify (uses `amplify.jsonc`)

Use this if your app was created with the new `aws amplifygen3` CLI.

1. **Root folder:** `amplify.jsonc` must be in the app root. This repo is a
   monorepo, so the app root is `frontend/`.
   - Create with: `aws amplifygen3 create --filter frontend`
   - Or change an existing app: `aws amplifygen3 app edit --app emberchat --root-dir frontend`
   - Check the CLI help if a flag name differs in your CLI version.
2. **No backend block.** Keep `name`, `deploy` and `spa_fallback`. Do not add
   `"backend"` to this file. The FastAPI backend and PostgreSQL are separate.
3. **Set the API URL for the production environment** (run from `frontend/`,
   the folder that holds `amplify.jsonc`):

   ```bash
   aws amplifygen3 var set VITE_API_BASE_URL https://api.example.com --env production
   ```

   For the preview environment, set a preview API URL or the same URL:

   ```bash
   aws amplifygen3 var set VITE_API_BASE_URL https://api.example.com --env preview
   ```

   The variable takes effect on the next deployment.
4. **Connect Git** in the Amplify console (repository + branch for the
   production environment) or deploy from your computer:

   ```bash
   aws amplifygen3 deploy
   ```

5. Copy the Amplify URL that Amplify shows (for example
   `https://main.<app-id>.amplifyapp.com` or the assigned environment URL).
   Put it in the backend `CORS_ORIGINS` now, then deploy the backend task
   again.
6. **Custom domain:** add `<APP_DOMAIN>` in Amplify. Amplify issues and renews
   the certificate and gives you the DNS records to add. Then update
   `VITE_API_BASE_URL` only if your API URL changed, and add the custom domain
   to `CORS_ORIGINS`.

Notes for Vite on Amplify:

- Amplify builds on Node.js 24; the project needs Node.js 18 or newer.
- `npm ci` needs the lockfile, which is in `frontend/package-lock.json`.
- `spa_fallback: "/index.html"` makes deep links such as `/chat` and
  `/users/1` work on reload.
- There is no `/api` rewrite in this setup. The frontend calls the ALB URL
  directly through `VITE_API_BASE_URL`.

### 9B. Amplify Hosting (classic, uses `amplify.yml`)

Use this if you connected the repository in the Amplify Hosting console and
it asks for a build specification (`amplify.yml`).

Add `amplify.yml` at the repository root:

```yaml
version: 1
frontend:
  phases:
    preBuild:
      commands:
        - cd frontend
        - npm ci
    build:
      commands:
        - npm run build
  artifacts:
    baseDirectory: frontend/dist
    files:
      - '**/*'
  cache:
    paths:
      - frontend/node_modules/**/*
```

Then:

1. In the Amplify Hosting console, open **App settings -> Environment
   variables** and add `VITE_API_BASE_URL` for the branch you deploy (for
   example the `main` branch), value `https://api.example.com`.
2. Add one **Rewrite** rule so client-side routes serve the app:

   | Source | Target | Status |
   | --- | --- | --- |
   | `</^[^.]+$|\\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>` | `/index.html` | `200` |

   (In the console choose **Save** and then **Add rule** in the Rewrites and
   redirects table.)
3. Redeploy the branch after adding the variable. Vite bakes the value into
   the build; an old build keeps the old value.
4. Copy the Amplify URL and put it into the backend `CORS_ORIGINS`, then
   redeploy the backend task.
5. Add your custom domain in Amplify Hosting -> **Domain management**.

### `amplify.jsonc` changes you may write

The current file is correct for this app. Only these additions are useful:

```jsonc
{
  "name": "emberchat",
  "deploy": {
    "install": "npm ci",
    "build": "npm run build",
    "output_directory": "dist"
  },
  "spa_fallback": "/index.html",
  "env": {
    "production": {},
    "preview": {}
  }
}
```

Environment variables are stored by Amplify (`var set`), not in this file.
Do not write secrets in this file.

---

## 10. Step 8 — Domain names and HTTPS

1. **Domain:** buy or transfer a domain (Route 53 or another registrar) and
   create a public **Route 53 hosted zone** for it.
2. **API certificate:** in **ACM** (same Region as the ALB), request a public
   certificate for `api.example.com`. Use DNS validation and create the
   validation record in Route 53. Wait for status **Issued**.
3. **ALB records:** attach the certificate to the ALB 443 listener. In Route
   53 create an **A (alias)** record `api.example.com` -> ALB DNS name.
4. **Frontend record:** in Amplify, add the custom domain `app.example.com`
   and create the DNS records Amplify shows. Wait for the domain status to be
   available.
5. **Update these values:**
   - Backend `CORS_ORIGINS`:
     `https://app.example.com,https://main.<app-id>.amplifyapp.com`
   - Backend `FRONTEND_URL`: `https://app.example.com`
   - Frontend `VITE_API_BASE_URL`: `https://api.example.com`
   - Redeploy the backend service (new task revision or force new deployment)
     and the frontend (new Amplify build).
6. Use HTTPS only. The app already sends HSTS when it sees
   `x-forwarded-proto: https` from the ALB. Do not send the `VERCEL` variable.

If you test first without a domain: use the ALB DNS name with `http://` for
`VITE_API_BASE_URL` and add the Amplify URL to `CORS_ORIGINS`. Switch to HTTPS
before real users.

---

## 11. Step 9 — Logs, monitoring and alarms

### Logs

- The container writes JSON lines to stdout. ECS `awslogs` sends them to the
  CloudWatch Logs group `/ecs/emberchat-api`.
- `LOG_TO_FILE=0` stops the app from writing files inside the container
  (container files are short-lived and are lost on restart).
- Useful fields in each `http_request` line: `request_id`, `method`, `path`,
  `status`, `duration_ms`, `sql_queries`, `sql_ms`, `client_ip`.
- The response header `X-Request-ID` matches `request_id` in the logs. Give
  that id to support or copy it from the browser Network tab.
- Startup line: `startup_complete` shows `redis_cache`, `serverless` (must be
  `false` on ECS) and `purge_task` (must be `true`).

Read logs:

```bash
aws logs tail /ecs/emberchat-api --follow --region <REGION>
```

Find errors in CloudWatch Logs Insights:

```text
fields @timestamp, level, message, request_id, path, status, duration_ms
| filter level = "ERROR" or level = "WARNING"
| sort @timestamp desc
| limit 50
```

Useful saved queries:

- `filter message = "http_request" and status >= 500`
- `filter message = "slow_query" or message = "ws_rejected"`
- `filter message = "password_reset_mail_failed" or message = "mail_not_configured"`

### Alarms (CloudWatch)

- ALB: `HTTPCode_ELB_5XX_Count` and `HTTPCode_Target_5XX_Count` above 0 for
  5 minutes.
- ALB: `UnHealthyHostCount` >= 1.
- ECS: CPU and Memory above 80% for 10 minutes; `RunningTaskCount` below 1.
- RDS: `CPUUtilization`, `DatabaseConnections`, `FreeStorageSpace`.
- AWS Budgets: a monthly cost alert (for example 20 USD, and a second alert at
  50 USD).

Enable ECS **Container Insights** (optional) for per-task metrics.
Enable **ALB access logs** to an S3 bucket if you need connection-level
debugging later.

---

## 12. Step 10 — How to update the app

### Frontend change (React)

1. Make the change and open a pull request.
2. Wait for CI to pass (`.github/workflows/ci.yml`, described in
   `docs/CI-CD.md`).
3. Merge to the branch that Amplify builds (`main` or `dev-1`).
4. Amplify builds and deploys automatically if Git is connected. If you use
   the CLI, run `aws amplifygen3 deploy` from `frontend/`.
5. Check the build log and the deployment status. Use **Redeploy** on the
   previous successful build to roll back.
6. If you changed `VITE_API_BASE_URL`, run `var set` (or edit the environment
   variable in Amplify Hosting) and deploy again. It is a build-time value.

### Backend code change (FastAPI)

1. Pull the latest code, run the local checks (`ruff`, `pytest`, frontend
   `lint` and `build`).
2. Build and push a new image tag to ECR:

   ```bash
   docker build -t emberchat-api .
   docker tag emberchat-api:latest \
     <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/emberchat-api:<TAG>
   docker push <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/emberchat-api:<TAG>
   ```

3. Register a new task definition revision with that image tag (edit the JSON
   and run `register-task-definition`, or use the ECS console).
4. Update the ECS service to the new revision:

   ```bash
   aws ecs update-service \
     --cluster emberchat \
     --service emberchat-api \
     --task-definition emberchat-api:<REVISION> \
     --force-new-deployment \
     --region <REGION>
   ```

5. Watch the deployment. The ALB health check `/chat/health` must pass before
   ECS stops the old task. The deployment circuit breaker rolls back if the
   new task does not become healthy.
6. Check the logs for `startup_complete` and test the app (section 13).

### Database change (new Alembic migration)

1. Take a manual RDS snapshot first.
2. Push a new image that contains the migration file.
3. Run the one-off migration task (`alembic upgrade head`, section 8.6).
4. Then update the ECS service to the new image.
5. For a destructive change (drop or rename a column), use two releases:
   first add the new column and keep both, then remove the old one in the next
   release. That way the old task can run during the rollout.

### Environment variable or secret change

1. Secrets Manager: put the new value (new version of the secret).
2. ECS: register a new task definition revision with the changed value (or
   same revision and `--force-new-deployment` for a secret value change).
3. Update the service and check that tasks restart.
4. Amplify variables: `var set NAME value --env production` (or the console)
   and deploy the frontend again.

### Rollback

| Layer | How to roll back |
| --- | --- |
| Frontend | In Amplify, redeploy the previous successful build. |
| Backend | Update the ECS service to the previous task definition revision. |
| Environment | Register the revision with the old value and update the service. |
| Database | Restore the RDS snapshot (this loses data written after the snapshot). |

---

## 13. Step 11 — Check everything after a deploy

Run these checks after the first deploy and after every backend or frontend
release.

### Backend checks

- [ ] Health check returns 200:

  ```bash
  curl -i https://api.example.com/chat/health
  ```

  Expect `{"response":"ok"}`.
- [ ] Target is healthy:

  ```bash
  aws elbv2 describe-target-health \
    --target-group-arn <TARGET_GROUP_ARN> \
    --region <REGION>
  ```

  Expect `State: healthy`.
- [ ] A protected route rejects a request without a token:
  `curl -i https://api.example.com/users/me` -> `401`.
- [ ] CORS allows the frontend origin:

  ```bash
  curl -i -X OPTIONS https://api.example.com/auth/login \
    -H "Origin: https://app.example.com" \
    -H "Access-Control-Request-Method: POST"
  ```

  Expect `access-control-allow-origin: https://app.example.com`.
- [ ] WebSocket connects from the browser: open the app, sign in, open
      DevTools -> Network -> WS. You should see `/chat/ws?ticket=...` with
      status `101` and a `ping` frame every 25 seconds. Send a message from a
      second browser and confirm it arrives without a page reload.
- [ ] Startup log says `serverless: false`, `purge_task: true`, and shows the
      cache as connected or off.
- [ ] No errors in the logs:
      `aws logs tail /ecs/emberchat-api --since 15m --region <REGION>`.
- [ ] RDS is reachable only from the app: the task starts without database
      errors and RDS "Publicly accessible" is **No**.

### Frontend checks

- [ ] Open `https://app.example.com` and sign in.
- [ ] Open `https://app.example.com/chat` directly (or reload the page on
      `/users`). You must see the app, not a 404. If you see a 404, check
      `spa_fallback` or the Amplify rewrite rule.
- [ ] Open DevTools -> Network. API calls must go to `https://api.example.com`
      (not `localhost:8000`, not a Vercel URL). If they go to localhost,
      `VITE_API_BASE_URL` was missing at build time: set it and redeploy.
- [ ] The chat-bubble loader appears while pages load, and the busy button
      loader shows while a form submits.
- [ ] Login with the email in different case or with spaces works. A bad
      password shows the "Sign in failed" notification, not "Cannot reach the
      server".
- [ ] Logout shows the "Signed out" notification.

### Feature checks

- [ ] Register a new account, then make it a superuser (section 3).
- [ ] As a superuser, create a region and a group, then assign permissions.
- [ ] Set visibility to Regional, pick that region, and open the Visibility
      page again. The saved choice stays.
- [ ] Two users in the same region can send messages; a user in another
      region sees the blocked warning. A message is deleted after 24 hours.
- [ ] Password reset: click **Forgot password** with a real inbox, receive the
      email from `MAIL_FROM`, open the link, set a new password, and sign in.
      The old session must be rejected after the reset.
- [ ] The reset link starts with `https://app.example.com/reset-password`.
      If it starts with `localhost`, set `FRONTEND_URL` and restart the task.

### Security checks

- [ ] `EXPOSE_PASSWORD_RESET_LINK` is `false`.
- [ ] `SECRET_KEY` is at least 32 bytes and is not in the repo or in Amplify
      frontend variables.
- [ ] No secret is in a `VITE_` variable. Open the built JS or check the
      Amplify variable list: only `VITE_API_BASE_URL` is needed.
- [ ] Only the frontend origin is in `CORS_ORIGINS`. A wrong origin causes
      CORS errors and WebSocket close code `4403`.
- [ ] HTTPS is on for both domains. HTTP redirects to HTTPS.
- [ ] RDS is not publicly accessible and its security group allows only the
      ECS security group.
- [ ] The FastAPI docs page `https://api.example.com/docs` is public by
      default. If you do not want it public, block it at the ALB/WAF or add a
      condition in the app before you share the app widely.
- [ ] Budget alert and billing alarm are active.

---

## 14. Step 12 — Cost and lowest-cost setup for one person

All prices below are **rough examples** for a small Region and change over
time. Always check the **AWS Pricing Calculator** and your **Billing** page.

| Item | Runs | Cost note |
| --- | --- | --- |
| Amplify hosting | Builds + CDN traffic | Build minutes, storage and transfer. Small for personal use. |
| ECR | Image storage | Cents per month for one small image. |
| ALB | Always | Fixed hourly charge plus usage. Usually the biggest fixed part. |
| ECS Fargate (`0.5 vCPU / 1 GB`, 1 task) | Always | Priced per vCPU-second and GB-second while the task runs. |
| RDS PostgreSQL (`db.t4g.micro`, single-AZ, 20 GB) | Always | Hourly instance charge plus storage and backup. |
| ElastiCache (optional) | Always | Skip it first. The app works with no cache. |
| SES | Per email | Very low for password reset emails. |
| Route 53 + domain | Always | Hosted zone per month plus domain registration per year. |
| CloudWatch | Usage | Logs storage and alarms; keep log retention short (for example 14 days). |

Expected total for the setup in this document is roughly **tens of US dollars
per month** even when nobody uses the app, mostly because the ALB, Fargate
task and RDS run all day. This is normal for a production-style setup.

### Cheapest AWS-only option for learning

- Keep the **frontend on Amplify**.
- Run **one small EC2 instance** (for example a `t4g.small` or the smallest
  size that runs the app) with Docker Compose: PostgreSQL, the API container
  and optionally Redis. Put Nginx or Caddy in front for HTTPS, or use an ALB
  only if you need one. One instance has one process for WebSockets, so
  real-time works with no extra work.
- Use **SES** for email, and put secrets in **Secrets Manager** or
  **SSM Parameter Store**.
- You are responsible for OS updates, Docker updates, backups and the
  security group. Take EBS snapshots and `pg_dump` backups on a schedule.

The Fargate + ALB + RDS setup costs more but removes OS patching. Use the EC2
option only if cost matters more than operations work.

### AWS Free Tier

AWS Free Tier rules for new accounts have changed over time. Do not assume a
12-month free tier for ALB, Fargate and RDS. Check the current Free Tier page
and create a Budgets alarm before you start.

### Scaling past one ECS task

Real-time events use the in-process `ConnectionManager`. If you need two or
more ECS tasks:

1. Add a shared pub/sub channel (for example Redis Pub/Sub on ElastiCache) so
   every task receives every event and sends it to its own sockets.
2. Then set desired count above 1 and add ECS service auto scaling on CPU or
   request count.
3. Keep the WebSocket ticket `SECRET_KEY` the same on every task.

Until then, keep **Desired tasks = 1**.

---

## 15. Step 13 — Troubleshooting table

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Login says "Cannot reach the server" / API calls go to `localhost:8000` | `VITE_API_BASE_URL` was not set for the Amplify build | Set it in Amplify variables and deploy a new frontend build. |
| CORS error in browser console, or WebSocket closes with code `4403` | The frontend origin is missing from `CORS_ORIGINS`, or has a trailing slash | Add the exact origin (`https://app.example.com`) to `CORS_ORIGINS`, update the ECS task, and check the startup/serving task. |
| WebSocket closes with `4401` | Expired or invalid ticket, or `SECRET_KEY` changed between tasks or restarts | Keep one `SECRET_KEY`; sign in again. A password reset intentionally invalidates old tickets. |
| WebSocket connects, then drops after about a minute | ALB idle timeout with no heartbeat reachable | Make sure the browser is on the new frontend (heartbeat every 25 s) and set the ALB idle timeout to 120 s. |
| `502` or `503` from the ALB | Target unhealthy: app crashed, wrong port, wrong health path or security group | Check `/ecs/emberchat-api` logs and the target health reason. Container port is `8000`; health path is `/chat/health`. |
| Task stops at start with a database or settings error | Missing `DATABASE_URL` or `SECRET_KEY`; wrong RDS endpoint; password not URL-encoded; RDS SG blocks the ECS SG | Fix the secret or SG, then update the service. |
| App starts but shows `serverless: true` or no purge loop | The `VERCEL` variable is set on the ECS task | Remove `VERCEL` and restart the task. |
| Password reset email is not sent | SMTP values are missing (`mail_not_configured` in logs), SES is in sandbox and the recipient is not verified, sender is not verified, or wrong SMTP credentials | Check the log line, verify sender/recipient identity in SES, and recreate SES SMTP credentials. |
| Reset link points to `localhost` | `FRONTEND_URL` is still the default | Set `FRONTEND_URL=https://app.example.com` on the ECS task and restart it. |
| Amplify build fails with "no package.json" | The app root is the repo root, not `frontend/` | Use `frontend/` as root (`app edit --root-dir frontend` or `create --filter frontend`) or use the root `amplify.yml` in section 9B. |
| Frontend opens, but reloading `/chat` gives 404 | SPA fallback is missing | Add `"spa_fallback": "/index.html"` to `amplify.jsonc` (new Amplify) or the rewrite rule (Amplify Hosting). |
| Login works, but real-time messages do not reach the other user | ECS service has more than one task, so users are on different in-process managers | Set desired count to 1, or add shared pub/sub (section 14). |
| Messages or pages fail with database errors after an update | A migration was not run before the new image started | Run `alembic upgrade head` as a one-off ECS task (section 8.6), then update the service. |
| Old password still works or old session still runs after reset | Reset link not used or token expired (30 minutes, single use) | Request a new reset link and use it once. A successful reset blocks old tokens by design. |
| New user cannot use admin pages | New accounts start as normal users | Promote the first account in the database (section 3), then sign in again to refresh permissions. |
| Amplify variable change has no effect | Vite reads `VITE_` values at build time | Deploy a new build after changing the variable. |
| ALB returns 504 on a slow request | Cold start or a long database query | Check CloudWatch `http_request` logs for `duration_ms` and `sql_queries`; use the small task size 0.5 vCPU and check slow query logs. |

---

## 16. Security and operations rules

- Keep the backend secrets out of git and out of Amplify frontend variables.
  Only `VITE_API_BASE_URL` is needed in the frontend build.
- Use IAM users/roles with the smallest permissions. Do not use root keys on
  your computer.
- Keep RDS and ElastiCache private. Security groups should name other security
  groups, not `0.0.0.0/0`, except for the ALB 80/443 listeners.
- Use HTTPS for both domains. Pass `FRONTEND_URL` and `CORS_ORIGINS` as `https`.
- Keep `EXPOSE_PASSWORD_RESET_LINK=false` and `SECRET_KEY` at 32+ random bytes.
- Take RDS snapshots before migrations and keep automated backups on.
- Keep one ECS task until shared pub/sub exists. Turn on the ECS deployment
  circuit breaker.
- Check CloudWatch alarms and AWS Budgets after every release.
- Run the checks in `docs/CI-CD.md` before every merge, and section 13 after
  every deploy.

---

## 17. Files in this repo that matter for AWS

| File | Role |
| --- | --- |
| `frontend/amplify.jsonc` | New AWS Amplify build settings and SPA fallback. |
| `frontend/vite.config.js` | Vite build config. The dev proxy is for local preview only. |
| `frontend/src/api/axios.js` | Uses `VITE_API_BASE_URL` (falls back to `http://127.0.0.1:8000`). |
| `frontend/src/hooks/useChatSocket.js` | Builds the WebSocket URL from `VITE_API_BASE_URL`; sends heartbeat every 25 s. |
| `Dockerfile` | Builds the FastAPI backend image; port 8000; health check `/chat/health`. |
| `requirements.txt` | Python dependencies used by the Docker image. |
| `backend/app/config.py` | Every backend environment variable name and default. |
| `backend/app/database.py` | PostgreSQL TLS and connection pool behaviour. |
| `backend/app/routers/chat.py` | Health endpoint `/chat/health`. |
| `backend/app/routers/messaging.py` | WebSocket `/chat/ws`, ticket check and Origin check. |
| `backend/app/main.py` + `backend/app/routers/messaging.py` | HTTP CORS and WebSocket Origin checks both use `CORS_ORIGINS`. |
| `docs/CI-CD.md` | CI checks and Docker/local test steps. |
| `docs/LOGGING.md` | Log fields, request ids and slow query fields. |
| `vercel.json`, `api/index.py` | Vercel only; not used on AWS. |
