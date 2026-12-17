# Free deployment (portfolio demo)

| Part | Where | Free plan notes |
|---|---|---|
| Web app (Next.js) | **Vercel** | Always on |
| API + background worker + DEMO systems (one service) | **Render** free web service | Sleeps after ~15 min without visitors; the first visit then takes 30-60 s |
| Database **and uploaded files** | **Neon** PostgreSQL | Sleeps when idle, wakes in under a second |
| Rate limiting (optional) | **Upstash** Redis | Without it, rate limits are kept in the service's memory |

How it fits together: the browser only talks to Vercel. Vercel forwards `/api/*` to Render, adding the visitor's
IP address and a shared secret (`EIP_PROXY_SECRET`). Render runs `Dockerfile` with `backend/start-hosted.sh`:
migrations, then one process with the API, the worker (`EIP_RUN_WORKER_IN_API`) and the simulated CRM / legacy API
(`EIP_EMBED_DEMO_SYSTEMS`, under `/demo-systems`). Uploaded CSV files are stored in PostgreSQL
(`EIP_STORAGE_BACKEND=database`) because Render's disk is temporary. The service runs with
`EIP_ENVIRONMENT=demo`: every security check stays on, and the SSRF exception covers only the embedded demo
systems on the loopback address.

Use the same region everywhere (this guide uses US East / N. Virginia). Never commit any of the values below.

## 1. Neon (database)
1. Sign up at neon.tech, **Create project**: PostgreSQL 16 or 17, region **AWS US East 1 (N. Virginia)**.
   Database name `neondb` (the default).
2. **Connect** dialog: turn **Connection pooling off** and copy the connection string. It looks like
   `postgresql://neondb_owner:XXXX@ep-name-123456.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require`.
   This is the **owner URL**.
3. **SQL Editor**: paste `scripts/neon-setup.sql`, replace `PASSWORD-HERE` with a long random password (letters
   and digits only), run it.
4. Build the **app URL**: the owner URL with `neondb_owner:XXXX` replaced by `eip_app:<that password>`:
   `postgresql://eip_app:<password>@ep-name-123456.us-east-1.aws.neon.tech/neondb?sslmode=require`

## 2. Upstash (optional)
Sign up at upstash.com, **Create Database** (Redis, region **us-east-1**, free). On its page copy the
**TCP / redis-cli** URL starting with `rediss://default:...` (not the REST URL).

## 3. Encryption key for stored credentials
In the project folder on your computer:
```
.venv\Scripts\python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
(macOS/Linux: `.venv/bin/python ...`.) Keep the printed value private.

## 4. Render (backend)
1. Sign up at render.com with GitHub. **New** > **Blueprint**, pick this repository. Render reads `render.yaml`.
2. Fill in the asked values:
   - `EIP_DATABASE_URL`: the **app URL** (step 1.4)
   - `EIP_MIGRATION_DATABASE_URL`: the **owner URL** (step 1.2)
   - `EIP_REDIS_URL`: the Upstash URL (or leave empty)
   - `EIP_CREDENTIAL_KEYS`: the key from step 3
3. **Apply**. The first build takes a few minutes. When it is live, open
   `https://<service-name>.onrender.com/healthz`: it must show `{"status":"ok"}`.
4. On the service's **Environment** page, copy the generated value of `EIP_PROXY_SECRET`.

## 5. Vercel (web app)
1. Sign up at vercel.com with GitHub. **Add New** > **Project**, import this repository.
2. **Root Directory**: `frontend`. Framework: Next.js (detected).
3. **Environment Variables**:
   - `EIP_API_URL` = `https://<service-name>.onrender.com` (no trailing slash)
   - `EIP_PROXY_SECRET` = the value copied in step 4.4
4. **Deploy**. Open the `https://<project>.vercel.app` address it gives you.

`EIP_API_URL` is built into the web app: after changing it, redeploy on Vercel.

## 6. Try it
Open the Vercel address (the first load can take up to a minute while Render wakes up), **Create account**, tick
**Load the demo workspace**, then follow the guided demo.

## Troubleshooting
| Symptom | Fix |
|---|---|
| "An internal error occurred" | Render > service > **Logs**; search for the reference number shown |
| Render deploy fails at `alembic upgrade head` | `EIP_MIGRATION_DATABASE_URL` is wrong, or uses the pooled host (`-pooler` in the name) |
| `password authentication failed for user "eip_app"` | the password in `EIP_DATABASE_URL` differs from the one in `neon-setup.sql` |
| Every visitor gets "Too many requests" | `EIP_PROXY_SECRET` differs between Vercel and Render |
| Pages load but every action fails | `EIP_API_URL` on Vercel is wrong; fix it and redeploy |

## Limits of the free setup
- Render sleeps when idle; jobs only run while it is awake (a visit wakes it).
- One shared simulated CRM serves every demo workspace and is reset when a demo workspace is loaded; its data
  is also lost when Render restarts. This is DEMO data only.
- Uploads are limited to 4 MB (`EIP_MAX_UPLOAD_MB`), below Vercel's request size limit.
