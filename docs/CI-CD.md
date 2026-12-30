# CI/CD pipeline: how it works and how to use it

This document explains the pipeline of this project. Read it to learn what the pipeline checks, how to run the same checks on your computer, and how to add a new check.

## 1. What CI and CD mean in this project

- **CI (continuous integration)**: a robot runs the checks every time someone pushes code or opens a pull request. The checks catch broken code, unsafe code and secrets before a person reviews the code.
- **CD (continuous delivery / deployment)**: the robot puts the code on a server. **This project has no CD step yet.** Section 8 shows how to add one later.

The pipeline lives in one file: `.github/workflows/ci.yml`. GitHub reads this file and runs the jobs on its own machines.

## 2. When the pipeline runs

| Event | What happens |
| --- | --- |
| Push to `main` or `dev-1` | All jobs run. |
| Open or update a pull request | All jobs run for the pull request branch. |
| "Run workflow" button in the **Actions** tab | All jobs run on the branch you select. |

The `push.branches` list is the allow list. A push to any other branch starts nothing. If your branch is not in that list, add it there:

```yaml
on:
  push:
    branches: [main, dev-1]
```

Other settings at the top of the file:

- `permissions: contents: read` gives the robot read-only access. Keep it that way unless a job needs more.
- `concurrency` cancels an older run when you push again to the same branch. This saves CI minutes.
- `cancel-in-progress: true` stops the old run in the middle. A cancelled run shows as "cancelled", not "failed".

## 3. The jobs

Each job runs on a fresh Ubuntu machine. A job does not keep files from another job.

### `backend` — Backend (lint, security, tests)

Six checks, from cheap to slow. A failing step stops the job.

| Step | Command | What it proves |
| --- | --- | --- |
| Import the app | `python -c "from app.main import app"` | Every import works. A broken import fails here with a clear message, before any test starts. |
| Migrations | `alembic heads` | The migration folder has exactly one head. Two heads mean the database cannot move forward without a merge. |
| Lint | `ruff check app tests` | No unused imports, no undefined names, no syntax errors. The rule set is `E4,E7,E9,F` (correctness only). It does not reformat the code. |
| Static security scan | `bandit -q -r app -ll` | No common Python security mistakes, such as `eval`, weak hashes or SQL built from strings. `-ll` shows only medium and high findings. |
| Dependency audit | `pip-audit -r ../requirements.txt` | No installed dependency has a known CVE. |
| Tests | `pytest -q` | The API, the auth flow and the WebSocket path work. |

This job runs with `REDIS_URL=""`. Each cache read is a miss, so the tests always read from the database.

### `cache` — Cache (real Redis)

The `backend` job never touches Redis. This job starts a real `redis:7-alpine` server as a **service container** and runs `tests/test_cache.py` against it.

- The service is a second container next to the job. The job reaches it at `localhost:6379`.
- `REDIS_URL=redis://localhost:6379/15` uses database 15 only. Other databases on that server stay untouched.
- `CACHE_TEST_REDIS=1` tells the tests that they may flush the cache. Without this flag the tests use `fakeredis` and never delete data.
- The health options make GitHub wait until Redis answers `PING`. This stops a "connection refused" race at the start.

The test suite also proves one cache hit end to end: it fills the cache, deletes the rows from SQLite, and still returns the message. So a broken cache reader becomes a red run, not a slow API.

### `postgres` — Postgres (migrations, tests)

The `backend` job runs the tests on SQLite. This job runs the same `pytest -q` on a real `postgres:16-alpine` service container.

- `DATABASE_URL=postgresql+asyncpg://chat:chat@localhost:5432/chat_test` points the app at the service. The user, password and database names come from the service `env` block.
- The `alembic upgrade head` step runs first, so the migration files are tested on Postgres and the tests run on the migrated schema.
- The health check waits for `pg_isready` before the first step.
- `REDIS_URL` stays empty, so the cache is off here and every read goes to Postgres.

The SQLite job is not changed. Both run, so a problem that only one database shows still fails the pipeline. The tests touch the database directly in two places (`promote_to_superuser` and the cache test that deletes rows). Both go through `run_sql()` in `backend/tests/test_app.py`, which works on SQLite and on Postgres.

### `frontend` — Frontend (lint, build, audit)

| Step | Command | What it proves |
| --- | --- | --- |
| Install | `npm ci` | The lockfile is correct and matches `package.json`. `npm ci` fails if they disagree. |
| Lint | `npm run lint` (oxlint) | No React mistakes, such as a missing key or an unused variable. Warnings do not fail the job; errors do. |
| Build | `npm run build` (vite) | The app compiles. A broken import or bad JSX fails here. |
| Audit | `npm audit --audit-level=high` | No dependency has a high or critical advisory. |

### `secrets` — Secret scan (gitleaks)

`gitleaks detect` reads every commit in the history and looks for keys, tokens and passwords. `--redact` hides the value in the log so the scan itself does not leak it.

The checkout uses `fetch-depth: 0`, because a shallow clone has no history to scan.

A real key that is already in the history must be **removed and rotated**. A new commit does not help, because the old commit still holds the key. A false positive goes into `.gitleaks.toml` under `allowlist`.

### `ci-success` — the gate

This job needs the other five and runs with `if: always()`. It fails when any needed job failed or was cancelled.

Set **`ci-success`** as the required status check in the branch protection rule. Then GitHub blocks the merge button even when a needed job failed, and you do not have to list five checks by hand.

## 4. Run the same checks on your computer

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

export DATABASE_URL="sqlite+aiosqlite:///./test_ci.db"
export SECRET_KEY="local-only-secret-key-0123456789abcdef0123456789"
export REDIS_URL=""
export DATABASE_POOL_SIZE=0
export CORS_ORIGINS="http://testserver,http://localhost:5173"

ruff check app tests
bandit -q -r app -ll
pytest -q
```

### Cache tests against a real Redis

```bash
docker run -d --name redis-ci -p 6379:6379 redis:7-alpine

cd backend
REDIS_URL=redis://localhost:6379/15 CACHE_TEST_REDIS=1 pytest -q tests/test_cache.py

docker stop redis-ci && docker rm redis-ci
```

Database 15 is used on purpose. Do not point `CACHE_TEST_REDIS=1` at a database that holds data you need.

### Tests against a real Postgres

The same command as CI. Start Postgres 16 with the user, password and database name that CI uses:

```bash
docker run -d --name pg-ci \
  -e POSTGRES_USER=chat -e POSTGRES_PASSWORD=chat -e POSTGRES_DB=chat_test \
  -p 5432:5432 postgres:16-alpine

cd backend
export DATABASE_URL="postgresql+asyncpg://chat:chat@localhost:5432/chat_test"
export SECRET_KEY="local-only-secret-key-0123456789abcdef0123456789"
export REDIS_URL=""
export DATABASE_POOL_SIZE=0

.venv/bin/alembic upgrade head
.venv/bin/python -m pytest -q

docker stop pg-ci && docker rm pg-ci
```

A temporary database is fine: the tests only add their own accounts and delete them with the container. Never point this run at a database that holds data you need.

### Run the API in Docker

`Dockerfile` builds the backend image and `docker-compose.yml` starts three containers: Postgres, Redis and the API.

```bash
docker compose up --build
# API docs: http://localhost:8000/docs   health: http://localhost:8000/chat/health
docker compose down        # stop
docker compose down -v     # stop and delete the database volume
```

The API container reads `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `CORS_ORIGINS`, `DATABASE_POOL_SIZE` and the logging settings (`LOG_LEVEL`, `LOG_FORMAT`, `SLOW_QUERY_MS`, `SLOW_REQUEST_MS`, `SQL_QUERY_WARN_COUNT`) from the compose `environment` block. Logs are JSON lines on stdout; see `docs/LOGGING.md` for the fields and events. The host names `db` and `cache` are the service names, not `localhost`. At start the container runs `alembic upgrade head`, then uvicorn. On the first start this creates the tables, and the app creates the default groups in the empty `chat` database.

The image runs as a non-root user (`appuser`), listens on port 8000 and has a health check on `/chat/health`. CI does not build the image yet; see section 8.

### Frontend

```bash
cd frontend
npm ci
npm run lint
npm run build
npm audit --audit-level=high
```

If all of these pass, the pipeline will almost always pass too. The only extra step on GitHub is the clean install on a fresh machine.

## 5. Add a new step

Put a step inside the job that owns the code:

```yaml
      - name: Type check backend
        run: mypy app
```

Add the tool to `backend/requirements-dev.txt` first, so the install step has it.

## 6. Add a new job

A job needs a name, a machine and steps:

```yaml
  docs:
    name: Docs (links)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Check links
        run: ./scripts/check-links.sh
```

Then add the job name to the gate, so a failure blocks the merge:

```yaml
  ci-success:
    needs: [backend, cache, frontend, secrets, docs]
```

Rules to follow:

- **One job, one purpose.** A failed job name tells you where to look.
- **Add `needs` only when order matters.** Separate jobs run at the same time and finish sooner.
- **Pin a version.** Use `@v4`, not `@main`, for an action. A new major version then cannot break your pipeline without a pull request.
- **Keep the time short.** Move a slow job out of `backend` only if it slows the feedback too much.

## 7. Secrets and variables

This pipeline needs **no repository secret**. Every value in `ci.yml` is a fake value that only works inside CI.

When a job needs a real secret:

1. Open **Settings → Secrets and variables → Actions** in the repository.
2. Add the secret there.
3. Read it in the workflow as `${{ secrets.NAME }}`.
4. Pass it to the step through `env:`, not through the command line, so it does not show in the log.

Never write a key in `ci.yml`, in a test file or in this document. The `secrets` job will fail the run, and the key stays in the git history.

## 8. What the pipeline does not do

| Missing | Effect | How to add it |
| --- | --- | --- |
| Deploy step | Nothing reaches a server. You deploy by hand. | Add a `deploy` job with `needs: [backend, cache, postgres, frontend, secrets]`, guard it with `if: github.ref == 'refs/heads/main'`, and use a GitHub **Environment** to hold the deploy key. |
| Docker image build | `Dockerfile` is not built in CI. A broken `COPY` or a new native package that needs a compiler fails only when you build by hand. | Add a job that runs `docker build -t emberchat-api .` after the tests, and put it in `needs` of `ci-success`. |
| Coverage gate | Low test coverage does not fail the run. | Run `pytest --cov=app --cov-fail-under=80`. |
| Frontend tests | Only lint and build run. No React test runs. | Add `npm test` after you add a test runner. |

## 9. Common failures and fixes

| Symptom | Cause | Fix |
| --- | --- | --- |
| No run appears after a push | The branch is not in `on.push.branches` | Add the branch name there. |
| `alembic heads` step fails | Two migration heads | Merge the two migrations into one. |
| `pip-audit` fails | A dependency has a CVE | Upgrade that package in `requirements.txt`, then run the tests again. |
| `npm audit` fails | A dependency has a high advisory | Run `npm audit fix` in `frontend`, then `npm run build`. |
| `gitleaks` fails | A key is in the history | Remove the key, rotate it, and add a false positive to `.gitleaks.toml`. |
| `test_ci.db` shows in `git status` | A local test run made the file | It is gitignored. Delete it if you want a clean tree. |
| Cache job cannot connect | Redis was not ready | The health check usually prevents this. Check the service log in the run page. |
| Postgres job fails on a boolean or a timestamp | SQLite is loose, Postgres is strict. Example: `SET is_superuser = 1` fails on a boolean column. | Use `TRUE` or a real boolean, and compare aware timestamps. Re-run the tests locally against the Postgres container (section 4). |
| Postgres job fails in `Apply migrations` | A migration file is broken or has two heads | Run `alembic upgrade head` locally against Postgres and read the error. |

## 10. Where to look when a run fails

1. Open the repository on GitHub and click the **Actions** tab.
2. Select the failed run. A red cross marks the failed job.
3. Open the failed step and read the last lines. The error is almost always there.
4. Run the same command on your computer with the same environment values. Section 4 lists them.
5. Fix the cause. Do not delete the step and do not weaken a check to get a green run.
