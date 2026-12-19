# Smart PG Management System

A web application for managing the daily operations of a paying guest (PG) or hostel: rooms and beds, residents, rent, deposits, complaints, feedback, visitors, leave records, and activity history.

**Live website:** [smart-pg-management-system-kfuh.onrender.com](https://smart-pg-management-system-kfuh.onrender.com/)

**GitHub repository:** [Dyamegowda/Smart-PG-Management-System](https://github.com/Dyamegowda/Smart-PG-Management-System)

The project has separate manager and resident portals. It uses MySQL for structured operational records and MongoDB for profile data, feedback, complaints, activity records, and uploaded files.

## What this system helps a PG manage

A PG manager often keeps room allocation, resident contacts, payments, complaints, visitor entries, and leave dates in separate notebooks or spreadsheets. Smart PG brings those tasks into one interface. The manager can see room availability, outstanding rent, unresolved complaints, pending documents, and residents currently away. Residents can sign in to report an issue, check its status and reply, and rate services.

The result is a clearer record of who is staying in each bed, what has been billed or paid, and which resident requests still need attention. The app records payments and payment methods; it does not move money or connect to a payment gateway.

## Screenshots and features

The screenshots below are from the hosted app. Public README copies hide resident names, contact details, and selected live records.

### 1. Manager overview

The dashboard summarizes rooms, total and vacant beds, active residents, rent collection and arrears, complaints, pending documents, residents on leave, food headcount, and feedback. Charts show monthly revenue, occupancy, complaint status, and service ratings. The recent-activity area gives the manager a quick view of updates.

![Smart PG manager dashboard](docs/screenshots/manager-dashboard.png)

### 2. Rooms and beds

The manager creates rooms with a sharing capacity and monthly rent per person. Each bed is shown as available or occupied, so the manager can select a valid bed during admission or transfer. Room status can be maintained or archived. Occupancy history keeps previous room and bed assignments for reference.

![Room and bed management](docs/screenshots/manager-rooms-beds.png)

### 3. Resident registration and directory

The manager registers a resident with a name, contact details, joining date, login email and password, and an available bed. The directory supports searching by name, email, room, or mobile number and shows current status and document completeness.

A resident profile keeps personal and guardian contact details, room history, and profile photo. From the profile the manager can transfer a resident, move them out, reactivate them, and add or verify documents. Moving a resident out disables their sign-in but preserves the stay history.

The manager can set or replace a registered resident’s login password from that resident’s profile. A password change invalidates the resident’s existing sessions.

![Resident registration and directory](docs/screenshots/manager-residents.png)

### 4. Rent and security deposits

For a selected month, the manager can generate missing rent bills for active residents or create a custom bill. The ledger tracks each bill, payments received, remaining due, and paid or pending status. A payment can be recorded in parts and its method (such as cash or UPI) is saved in the history. The app can create a PDF receipt for a recorded payment.

The deposit section records a deposit received or refunded and its payment method. It shows balances and deposit history by resident. These are records entered by the manager; the app does not process bank, UPI, or card transactions.

![Rent ledger and deposit management](docs/screenshots/manager-rent-deposits.png)

### 5. Complaints and replies

A resident can file a complaint by category, set its priority, describe the issue, and attach an optional evidence photo. The resident portal shows that resident’s complaint history and status.

The manager can filter the queue by status, category, or room, then update the complaint status and write a reply. A reply is required when resolving a complaint. Residents can see the manager’s response in their own portal.

![Manager complaint queue](docs/screenshots/manager-complaints.png)

![Resident complaint form and history](docs/screenshots/resident-complaints.png)

### 6. Resident feedback

Residents can rate Food, Cleanliness, Water, Wi-Fi, Maintenance, and their Overall stay on a 1-to-5 scale, then add suggestions. The manager can review submitted feedback and compare service ratings on the dashboard. Feedback is linked to the resident account and is not shown in another resident’s portal.

![Resident feedback form](docs/screenshots/resident-feedback.png)

![Manager feedback page](docs/screenshots/manager-feedback.png)

### 7. Visitor register

The manager records a visitor’s name, mobile number, purpose, and the resident being visited at check-in. The register keeps entry and exit times; the manager can mark a visitor as checked out.

![Visitor check-in and register](docs/screenshots/manager-visitors.png)

### 8. Leave and food planning

The manager records a resident’s departure date, expected return, and reason. On return, the actual date can be recorded. The dashboard uses current leave records to calculate residents away and the food headcount, helping the PG plan meals.

![Leave register and food planning](docs/screenshots/manager-leave-food.png)

### 9. Activity log

The activity page lists recent actions by managers and residents, such as admissions, room changes, billing, payments, complaint updates, and password resets. It helps the manager review what changed and when. It is an application history view, not an immutable or tamper-proof audit service.

![Recent manager and resident activity](docs/screenshots/manager-activity-log.png)

### 10. Digital ID and protected files

The manager can generate a resident ID PDF with a QR code for verification on the same reachable website. Resident photos, document uploads, and complaint evidence are served through application routes with access checks rather than public file links. Use masked identity samples for demonstrations.

## How the main workflow works

~~~mermaid
flowchart TD
    A[Manager signs in] --> B[Create rooms and beds]
    B --> C[Register resident and assign bed]
    C --> D[Manage rent, deposits, and documents]
    C --> E[Record visitors and leave]
    C --> F[Resident signs in]
    F --> G[Submit complaint or feedback]
    G --> H[Manager reviews and replies]
    D --> I[Dashboard and activity update]
    E --> I
    H --> I
~~~

In day-to-day use, the manager first creates available rooms and beds, then registers a resident and assigns a bed. During the stay, the manager records bills, payments, deposits, visits, and leave. Residents use their own login to submit complaints and feedback. The manager responds to complaints, and the dashboard and activity page reflect those changes.

## Application and data flow

~~~mermaid
flowchart LR
    U[Manager and resident browsers] --> W[Flask application]
    W --> S[(MySQL)]
    W --> M[(MongoDB and GridFS)]
    W --> V[Pages, charts, PDFs, and QR IDs]
~~~

MySQL stores the relational records used for room allocation and rent:

- rooms, beds, residents, and assignments
- bills, payments, and deposits
- visitors and leaves

MongoDB stores profile extensions, complaints, feedback, and activity entries. MongoDB GridFS stores uploaded photos, documents, and complaint evidence with metadata linked to resident IDs. The two databases are separate services; one database transaction cannot atomically commit a write to both.

## Local run guide (Windows PowerShell)

### Prerequisites

Install Python 3.11 or 3.12, MySQL Server, and MongoDB Community Server on the computer. The default local setup expects MySQL on 127.0.0.1:3306 and MongoDB on 127.0.0.1:27017. Keep the services installed and available.

### Start with local databases

Open PowerShell in the project folder and run:

~~~powershell
Set-Location "C:\Users\user06\OneDrive\Desktop\Dyams\DBMS ABL"
.\run.cmd
~~~

On first launch, the script creates the project virtual environment, installs requirements, checks the database services, and initializes missing schema/indexes. Enter the local MySQL password when prompted. On first manager setup, create and confirm a private manager password in the terminal. The browser opens the sign-in page at [http://127.0.0.1:5000/login](http://127.0.0.1:5000/login).

- Manager username: **Gowda**
- Resident username: the email entered during resident registration; the manager sets the resident password.
- Keep the terminal open while using the site. Press Ctrl+C to stop it.
- This mode uses the laptop’s own databases. Its records are separate from the deployed website’s cloud records.

If the project is cloned into a different folder, replace the path in Set-Location with that folder. PowerShell uses Set-Location or cd; the Command Prompt /d switch is not used.

### Use the same cloud records as the deployed site

To run the website locally while reading and writing the shared Aiven MySQL and MongoDB Atlas databases, use:

~~~powershell
Set-Location "C:\Users\user06\OneDrive\Desktop\Dyams\DBMS ABL"
.\run-cloud.cmd
~~~

This launcher reads the private render.env file in your Windows Downloads folder. If it is not there, it opens a file picker. The file contains cloud database credentials and must never be committed to GitHub. Atlas must allow the laptop’s current public IP address.

When both the deployed app and localhost use these same cloud databases, a record added in either portal is visible to the other after refresh. run.cmd uses local databases instead, so local-only data will not appear on Render. Workbench and Compass can also view the shared data when connected to the same Aiven and Atlas services.

### Apply code changes

The local launcher runs Flask with debug mode off. After editing Python or template files, stop the local server with Ctrl+C and run .\run.cmd again to load the changes.

For the deployed site, push the code to the connected GitHub branch and wait for Render’s deployment to finish. With Render auto-deploy enabled, a successful push triggers a new deployment. Database records are stored separately and are not uploaded to GitHub.

### Change the manager password

Stop the local server first, then run this command in PowerShell:

~~~powershell
.\.venv\Scripts\python.exe set_manager_password.py
~~~

The local password hash is stored under instance and excluded from Git. For Render, set the manager hash as the private PG_MANAGER_HASH environment variable. Never publish the password or hash. Residents’ passwords are set or reset by the manager from the resident profile.

## Technology stack

| Part | Technology |
| --- | --- |
| Server application | Python 3.11/3.12, Flask |
| Sign-in and sessions | Flask-Login, Werkzeug password hashing |
| Templates and interface | Jinja, HTML, CSS, JavaScript |
| Dashboard charts | Chart.js |
| Relational data | MySQL with mysql-connector-python |
| Documents and flexible records | MongoDB with PyMongo and GridFS |
| PDF and QR output | ReportLab, qrcode, Pillow |
| Local launch | Windows batch files and Python virtual environment |
| Public hosting | Render; code is versioned in GitHub |

## Important files

| Path | Purpose |
| --- | --- |
| app.py | Routes, sign-in, access control, validation, and application actions |
| db.py | MySQL, MongoDB, GridFS connections and indexes |
| schema.sql | MySQL tables and constraints |
| demo_queries.sql | Example SQL statements for DBMS practice |
| templates/ | Manager, resident, and sign-in pages |
| static/ | Styles, scripts, and service worker assets |
| run.cmd | Starts the app with local databases |
| run-cloud.cmd | Starts the local app with the shared cloud databases |
| start_pg.py | Windows setup and database connection checks |
| docs/screenshots/ | README screenshots with private sample records obscured |

## Security and project limits

Passwords are stored as hashes. Manager and resident routes are separated, resident pages are restricted to the signed-in resident’s records, file routes check access, SQL uses parameters, and form posts include CSRF checks. Keep instance/manager.hash, render.env, .env files, database certificates, backups, and real resident documents out of the repository.

This is a single-property academic project, not a complete property-management SaaS. It records cash/UPI/payment entries but does not collect money, send password-reset emails or messages, or provide multi-property or multiple-manager administration. Chart.js is loaded from a CDN, so charts need an internet connection.

## Push the README, screenshots, and cloud launcher to GitHub

From the project folder, review the file list and commit the README, redacted screenshots, and `run-cloud.cmd` launcher:

~~~powershell
git status --short
git add README.md docs/screenshots run-cloud.cmd
git commit -m "Document Smart PG features and add screenshots"
git push origin main
~~~

After the push, check the repository’s README and the Render deployment status.
