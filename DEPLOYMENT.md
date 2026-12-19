# Deploy Smart PG Management System

## 1. Verify locally

From the project directory in Windows PowerShell, run `.\run.cmd`. Sign in on the Manager tab as `Gowda` with your configured private password. In Residents, register a resident with a password and confirmation. Open an existing profile to set or reset its login password. The reset is stored in MySQL and also invalidates that resident's existing login sessions.

The local manager hash is stored in `instance/manager.hash`. Never upload it or a plaintext password to GitHub. For a new installation or password rotation, run:

```powershell
.\.venv\Scripts\python.exe set_manager_password.py
```

Use a long, unique manager password before public deployment. The username remains Gowda. Restart the local app after rotation and update the cloud hash as well.

## 2. Push the source code to GitHub

Create an empty repository called `Smart-PG-Management-System` at https://github.com/new. Prefer a private repository initially. The deployed website can be public regardless of repository visibility.

```powershell
Set-Location "C:\Users\user06\OneDrive\Desktop\Dyams\DBMS ABL"
git init
git add .
git diff --cached --name-only
# Review the staged list before committing. No private data, certificates or credentials.
git commit -m "Smart PG manager login and resident password management"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/Smart-PG-Management-System.git
git push -u origin main
```

If git was already initialized or origin exists, use the existing repo and remote. Do not force-push. The ignore file excludes the private hash, environment files, logs, backups and the virtual environment.

## 3. Provision shared databases

- At https://console.aiven.io/ create a MySQL service and a database called `smart_pg`. Copy the service hostname, port, username and password. Download the CA certificate. Use an account scoped to the PG database with the permissions necessary for its tables.
- At https://cloud.mongodb.com/ create a MongoDB Atlas cluster, a database user with read/write access to `smart_pg`, and an application connection URI. Allow-list the laptop's public IP, and later the hosting service's outbound address. Avoid allowing all IPs when using real data. Railway static outbound IP availability depends on the plan.
- Keep both databases persistent. The app uses the same SQL resident IDs in MongoDB GridFS and other collections.
- If starting fresh, use the initialization command in the next section. If preserving an existing PG, first back up both databases, temporarily stop writes, migrate the MySQL rows and MongoDB collections (including `fs.files` and `fs.chunks`) into the corresponding empty cloud databases, preserve IDs and verify the results. MySQL Workbench export/import and MongoDB Database Tools mongodump/mongorestore can perform this migration. Do not merge into a populated cloud database blindly or use destructive restore flags.

## 4. Configure the laptop for the shared data

In the project directory, run the following in PowerShell. Use the provider-supplied address and certificate details. Secret values are prompted without echoing.

```powershell
$env:MYSQL_HOST = Read-Host "Cloud MySQL host"
$env:MYSQL_PORT = Read-Host "Cloud MySQL port"
$env:MYSQL_USER = Read-Host "Cloud MySQL user"
$env:MYSQL_PASSWORD = [System.Net.NetworkCredential]::new("", (Read-Host "Cloud MySQL password" -AsSecureString)).Password
$env:MYSQL_DB = "smart_pg"
$env:MYSQL_SSL_CA = Read-Host "Full path to downloaded MySQL CA PEM file"
$env:MONGO_URI = [System.Net.NetworkCredential]::new("", (Read-Host "MongoDB Atlas URI" -AsSecureString)).Password
$env:MONGO_DB = "smart_pg"
$env:PG_MANAGER_HASH = (Get-Content ".\instance\manager.hash" -Raw).Trim()
Remove-Item Env:PG_PRODUCTION -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe init_db.py
if ($LASTEXITCODE -eq 0) { .\run.cmd }
```

The bootstrap creates missing tables and indexes in the named cloud database. It does not delete rows. Run these environment commands each new terminal session, or use your own securely stored local configuration. When the app is running locally, sign in and verify the cloud records.

## 5. Deploy the application on Railway

1. At https://railway.com/ choose a new project, deploy from GitHub, and select the repository and main branch.
2. The included Dockerfile installs Gunicorn and serves Flask on Railway's assigned port. Leave the Dockerfile start command in place. In the service's Variables tab, configure values as listed below.
3. For the manager hash, copy the local file directly to the clipboard using `(Get-Content .\instance\manager.hash -Raw).Trim() | Set-Clipboard`, then paste it into the private `PG_MANAGER_HASH` variable. Do not print or commit it.
4. Generate a separate random session signing key with ` .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))" | Set-Clipboard` and paste it into the `SECRET_KEY` variable. Keep it stable across deploys. Clear the clipboard once both secrets are entered.
5. Apply variables. If using strict database IP allow-lists, configure hosting outbound addresses and allow-list them before the application connects.
6. Deploy and check the logs. In the service Settings, use Public Networking / Generate Domain to obtain the HTTPS public URL.
7. Do not share the manager credentials publicly. Only authorized residents receive their own email and password.

| Variable | Setting |
| --- | --- |
| PG_PRODUCTION | 1 |
| SECRET_KEY | Random private session signing key |
| PG_MANAGER_HASH | Private manager hash from the laptop |
| MYSQL_HOST | Cloud MySQL hostname |
| MYSQL_PORT | Cloud MySQL port |
| MYSQL_USER | Cloud database username |
| MYSQL_PASSWORD | Cloud database password |
| MYSQL_DB | smart_pg |
| MYSQL_SSL_CA_PEM | Entire provider CA certificate text, including BEGIN/END CERTIFICATE lines |
| MONGO_URI | Atlas application connection URI |
| MONGO_DB | smart_pg |

The deployed app enables secure cookies and requires a verified MySQL TLS connection. Hosting, IP allow-list options and database plans may have costs. Configure a secure managed database and backup policy before using real personal information. The app has basic authentication and access control, but additional production security measures such as rate limiting, monitoring and independent review are recommended before use with real residents.

## 6. Confirm both apps use the same cloud data

On the public URL, log in as the manager and create a fictional resident. Open the public URL in a private window, log in as that resident and send a complaint or feedback. Refresh the local manager portal and verify the same record. Change the resident password locally and verify that the old password and existing session fail on the public URL. Test with fictional information only.

For local SQL inspection, use MySQL Workbench with the same cloud host, port, database credentials and CA certificate. Connect MongoDB Compass to the same Atlas URI. No duplicate local database is automatically synchronized for offline use.

## 7. Publish changes

Edit the code locally, test using isolated databases, then push:

```powershell
git add .
git commit -m "Update Smart PG features"
git push origin main
```

## 8. Response time and refresh

The Docker defaults use two Gunicorn workers with two threads each. With
PG_PRODUCTION=1 each worker can use two lazy read connections and two
transaction connections. Allow up to eight MySQL connections per running
instance, plus any laptop or overlapping deployment connections.
MYSQL_POOL_SIZE sets the capacity of each pool separately.

The dashboard sends four SELECT statements in one request while MongoDB
reads run in parallel. The read pool uses autocommit and retries a dropped
connection once. Keep writes in sql(True) for locks and rollback. Dashboard
and resident history refreshes fetch live data without reloading the page.
The dashboard Server-Timing header includes mysql duration within app duration.

To measure the actual deployed response time, open Chrome DevTools > Network,
select the page's document request, and check the Timing tab (Waiting/TTFB) and
the `Server-Timing: app;dur=...` response header. The latter measures Flask's
server-side processing in milliseconds. Compare several refreshes before and
after deployment, separately from the first/cold request.

If it remains slow, check deployment resource usage and the geographic regions
of the Flask, MySQL and MongoDB services. Keeping them near one another reduces
database network latency. Do not change regions, database access rules, plans,
or increase worker/pool counts without checking the limits and connectivity.

Railway automatically deploys new commits when GitHub autodeploy is enabled. Application data changes are shared immediately through the cloud databases and become visible in both portals on refresh without a Git commit. Code changes made elsewhere on GitHub can be pulled locally with `git pull origin main`.

The cloud accounts, repository, migrated data and public URL must be configured and verified before this is a live deployment.
