# Smart PG Management System
**Hybrid SQL and NoSQL Databases** · DBMS ABL

A local manager/resident website with Flask, MySQL, MongoDB and GridFS. The project starts with an empty database so you can enter your own fictional demonstration data. No SQL-only or JSON fallback is used: both databases are required.

## Run on this Windows PC

Open Command Prompt in the DBMS ABL folder and run `run.cmd`. This launcher uses an existing Python virtual environment or installs the dependencies in a new one. It connects to MySQL on port 3306 and MongoDB on port 27017 and runs the create-if-missing statements in schema.sql. Both databases are named `smart_pg`. These tables are independent of the older `pg_manager` schema.

Enter the MySQL password when prompted. The only manager username is `Gowda`. The launcher reads the private hash in `instance/manager.hash`, or prompts for setup if there is no hash or configured `PG_MANAGER_HASH`. Older plaintext manager settings are ignored. Keep the terminal open while using the app. Stop with Ctrl+C.

## Two account types

| Login | Access |
| --- | --- |
| Manager | Open the manager tab with username `Gowda`. Register residents, manage rooms, photos and documents, assign beds, handle rent, deposits, visitors and leave, issue ID cards and receipts, review activity, respond to complaints and view feedback. |
| Resident | Sign in with the email and password set during admission. Submit complaints with optional photos, see personal status and manager replies, submit six ratings and suggestions, and review personal feedback. |

To test both accounts, keep the manager signed in and open the resident login in a private window. On the manager screen choose Residents, open a profile and use the Resident login password card to set or reset the password and confirm it. The old password and existing login sessions are invalidated. Moving out disables resident sign-in. Only residents can submit complaints and feedback. Only the manager can change complaint status. Resolving an issue requires a reply.

## Optional Docker setup

1. Install Docker Desktop with WSL 2 support, start it, and extract `Smart_PG_Manager.zip`.
2. In PowerShell, enter the extracted `Smart_PG_Manager` folder. Run:

```powershell
Copy-Item .env.example .env
# Optional but recommended: edit .env and change all passwords and SECRET_KEY.
notepad .env
$env:PG_MANAGER_HASH = (Get-Content instance/manager.hash -Raw).Trim()
docker compose up --build -d
docker compose ps
docker compose logs -f web
# Ctrl+C exits the log viewer only; the application stays running.
Start-Process http://localhost:5000
```

The manager username is `Gowda`. Run the owner password setup if needed and set `$env:PG_MANAGER_HASH = (Get-Content instance/manager.hash -Raw).Trim()` before Docker Compose startup. Keep the hash private. Use URL `http://localhost:5000`. Both databases run as private containers, and only the web app is exposed on the local machine. Docker initializes the MySQL schema on first start and keeps data in named volumes.

To stop/start: `docker compose down`, then `docker compose up -d`. Do **not** run `docker compose down -v` unless you want to erase both databases. If port 5000 is in use, change the host mapping in `compose.yaml` from `127.0.0.1:5000:5000` to `127.0.0.1:5001:5000`.

### Alternative: native MySQL and MongoDB (without Docker)
Install Python 3.11 or 3.12, MySQL Server 8.0+ (8.4 recommended), and MongoDB Community Server 7+ (with `mongosh` optional). Start both services. MySQL defaults to 3306 and MongoDB to 27017. Ensure the MySQL command-line tool is on PATH or use MySQL Workbench to execute all of `schema.sql` as root. The following commands use Windows PowerShell; enter your actual credentials. For a locally authenticated MongoDB, set its full authenticated URI instead of the default URI below. Do not expose an unauthenticated MongoDB to the network.

```powershell
# In the extracted Smart_PG_Manager folder
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Run schema.sql once. The mysql client must be on PATH.
mysql -u root -p -e "SOURCE schema.sql"
$env:MYSQL_HOST = '127.0.0.1'
$env:MYSQL_PORT = '3306'
$env:MYSQL_USER = 'root'
$env:MYSQL_PASSWORD = Read-Host 'Enter MySQL password'
$env:MYSQL_DB = 'smart_pg'
$env:MONGO_URI = 'mongodb://127.0.0.1:27017'
$env:MONGO_DB = 'smart_pg'
$env:PG_MANAGER_HASH = (Get-Content instance/manager.hash -Raw).Trim()
$env:SECRET_KEY = 'replace-with-a-long-random-secret'
.\.venv\Scripts\python.exe app.py
```

Then open http://localhost:5000. If your installed Python version differs, change `py -3.12` accordingly. The app checks both databases and creates MongoDB indexes at startup. Native mode does not automatically load `.env`; use the environment variables shown. To stop, press Ctrl+C. The database data remains. Use a dedicated limited MySQL user for non-demo usage.

## Public deployment and local data synchronization

See [DEPLOYMENT.md](DEPLOYMENT.md) for the GitHub and Railway deployment procedure, TLS-verified MySQL, MongoDB Atlas, private manager credentials, and shared cloud records.

## Demonstration sequence
1. Log in as manager. Add MJ01 (2-share), MJ02 (3-share) and MJ03 (4-share) under Rooms & beds. Set rents (suggested 5500, 4750, 4500).
2. In Residents, register a fictional resident with a unique email, password of at least eight characters, profile details and a sample photo. Select one available bed.
3. View the individual profile. Upload a fictional masked identity document, preview it, verify it, and download it. The required-document indicator checks three categories (masked Aadhaar, college/employee ID and agreement).
4. Transfer to another available bed. Inspect the previous stay. Move out to deactivate a resident while preserving history; readmit if needed. Archive an empty room to remove it from active inventory. Rooms under maintenance are not allocatable. A bed with history cannot be deleted by reducing capacity.
5. Generate monthly rent bills. Record a partial payment and then the balance; download a receipt. Record a deposit and a refund.
6. In a private browser window, sign in using the resident's email/password. Submit a complaint with an optional photo and feedback. The manager can filter by category, room or status, update the complaint and see feedback and logs. The resident can view their own complaints, replies and feedback. The manager handles rent, receipts and ID cards.
7. Check in/out a visitor, record a leave and mark a return. The dashboard shows today's headcount for meals (active residents minus residents currently away).
8. Download a digital resident ID PDF; its QR opens the manager-authenticated verification route on the same host. On the default localhost setup the QR works on that computer, not a separate phone. Use a secure reachable deployment and configured host for phone-based verification.

## Test commands
Static verification: `python -m compileall -q app.py db.py tests` and the Jinja templates parse successfully. Full integration test (creates synthetic records and leaves them in the database; use a disposable demo instance):

```powershell
docker compose exec web python -m tests.smoke
```

Native alternative: `.\.venv\Scripts\python.exe -m tests.smoke` from the same terminal with environment variables set. The test uses Flask's test client and both real databases, covers registration, transfers, rejected duplicate bed, GridFS files and authorization, PDF outputs, payments, complaints, feedback, visitors and leaves. Set PG_MANAGER_HASH and PG_TEST_MANAGER_PASSWORD in an isolated test environment, using matching values. The latter is used only by the test client. Run this test only against disposable databases.

## Database inspection for DBMS ABL (Docker)
```powershell
docker compose exec mysql mysql -u pguser -p smart_pg
# At mysql> enter the commands in demo_queries.sql, or SHOW TABLES;
docker compose exec mongo mongosh -u pgadmin -p --authenticationDatabase admin smart_pg
# At the mongosh prompt enter: show collections
# db.profiles.find({}, {resident_id:1, organization:1})
# db.complaints.find({}, {resident_id:1, category:1, status:1})
# db.fs.files.find({}, {filename:1, metadata:1})
```
Passwords are in your `.env` (or the defaults in `.env.example`). Do not put real identity documents or credentials into a classroom demo.

## Files
- `app.py`: authentication, authorization, validation, business logic, views and PDF routes.
- `db.py`: MySQL transactions, MongoDB and GridFS connectivity/indexes.
- `schema.sql`, `demo_queries.sql`: relational schema and demonstration queries.
- `templates/`, `static/`: green responsive manager/resident web interface and charts. Chart.js loads from a CDN; chart values remain visible offline.
- `compose.yaml`, `Dockerfile`, `.env.example`: local deployment.
- `tests/smoke.py`: optional live integration check.
- run.cmd and start_pg.py launch the Windows version and prepare the two databases.

## Design limits and security
Local, single-PG academic implementation, not a hardened production service. Authentication and ownership checks restrict resident access, manager-only file routes protect identity documents, CSRF checks cover form posts, and parameterized SQL and upload validation are used. No public file URLs. There is no password reset email, payment gateway, antivirus scanning, encrypted storage, automatic backups, multi-manager role administration, or tamper-proof auditing. Only masked Aadhaar should be used; the software does not validate Aadhaar redaction itself. Receipts are acknowledgments, not tax invoices. Archived rooms and moved-out residents intentionally retain history instead of destructive deletion. No prorating of rent. Chart.js requires network access for graphical charts; data labels remain available. MySQL operations use a serialized write lock, relational constraints, and transactions. MongoDB writes and SQL writes cannot participate in a single ACID transaction; registration attempts compensation, other cross-database updates and activity logging may require manual reconciliation after a database/network failure. Always verify both records before retrying a failed operation. Do not use actual sensitive documents without production security and legal/privacy review.
