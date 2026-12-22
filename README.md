# SportSphere: Cloud-Based Sports Event Management and Ticketing Platform

**SportSphere** is a production-ready, role-based web application built with **Python Flask**, responsive **HTML5/CSS3**, and the **AWS SDK (Boto3)** integrating **Amazon DynamoDB** and **Amazon SNS**.

---

## 1. Problem Statement

Traditional sports event ticketing systems often suffer from manual seat tracking, race conditions that cause **overselling** during peak match drops, fragmented organizer analytics, and delayed booking confirmations.

**SportSphere** solves these challenges with a cloud-native architecture that delivers:
- **Real-time atomic seat management** using Amazon DynamoDB conditional transactions (`TransactWriteItems`).
- **Automated booking confirmation alerts** published via Amazon SNS immediately after checkout.
- **Strict Role-Based Access Control (RBAC)** separating Attendees, Organizers, and Administrators.
- **Credential-free AWS security** using IAM Roles and environment-driven configuration (`.env`).

---

## 2. Architecture Overview

```mermaid
flowchart LR
    User["Attendees / Organizers / Admins<br/>(Web Browser)"] -->|HTTP/HTTPS| Nginx["Nginx Reverse Proxy<br/>(Port 80/443)"]
    Nginx -->|Proxy Pass| Gunicorn["Gunicorn WSGI<br/>(127.0.0.1:5000)"]
    Gunicorn --> Flask["SportSphere Flask App<br/>(Modular Blueprints + CSRF + RBAC)"]
    Flask -->|Boto3 / IAM Role| DDB["Amazon DynamoDB<br/>Users | Events | Bookings"]
    Flask -->|Boto3 / IAM Role| SNS["Amazon SNS<br/>Ticket Confirmation Topic"]
    SNS -->|Email / SMS / SQS| Sub["Confirmed Subscribers"]
```

### Key Tech Stack
- **Backend:** Python 3.10+, Flask 3.1 (Blueprints, Werkzeug password hashing, custom CSRF middleware, structured error handlers)
- **Frontend:** Responsive HTML5, modern CSS3 design system (`static/css/styles.css`), lightweight progressive JS (`static/js/app.js`)
- **Cloud Database:** Amazon DynamoDB (On-Demand `PAY_PER_REQUEST`, 3 tables + GSIs, transactional seat locking)
- **Cloud Notifications:** Amazon SNS (`sns_service.py` with structured `MessageAttributes` & resilient error handling)
- **Deployment:** Gunicorn + systemd + Nginx on EC2 Ubuntu with IAM Instance Role (no hardcoded AWS keys)

---

## 3. User Roles & Capabilities

| Role | Capabilities |
| --- | --- |
| **Attendee** | Register/sign in, browse & filter upcoming sports events (by keyword, sport, availability), view real-time seat counters, book tickets atomically, view printable digital receipts, cancel confirmed bookings (releasing seats), and receive Amazon SNS ticket confirmation alerts. |
| **Organizer** | All Attendee features plus **Organizer Studio**: create, edit, and delete owned sports events (title, sport, date/time, venue, total seats, price, description), safe seat-capacity validation, live ticket sales metrics, occupancy percentages, revenue totals, and per-event attendee rosters. |
| **Administrator** | Full **Admin Console**: platform KPIs, manage user accounts & update RBAC roles (self-demotion/self-deletion protected), oversee all events and bookings platform-wide, and monitor live **Amazon DynamoDB / SNS health** alongside a filterable **Activity Audit Log**. |

---

## 4. Repository Structure

```text
sportsphere/
├── app.py                     # Flask app factory, blueprints, CSRF, security headers, errors
├── config.py                  # Environment configuration (.env loader; no hardcoded AWS keys)
├── db.py                      # Boto3 DynamoDB data layer + atomic TransactWriteItems logic
├── db_init.py                 # Idempotent DynamoDB table creator & sample data seeder
├── sns_service.py             # Dedicated Amazon SNS confirmation/cancellation publisher
├── auth_utils.py              # Password hashing, RBAC decorators, CSRF & input validators
├── activity_log.py            # Thread-safe structured audit logging for Admin & CloudWatch
├── requirements.txt           # Pinned Python dependencies
├── .env.example               # Environment variable template
├── .gitignore                 # Excludes secrets, venvs, logs, caches
├── routes/
│   ├── __init__.py
│   ├── main.py                # Landing page, event catalog, event detail, /health JSON API
│   ├── auth.py                # Register, login, logout (POST), profile
│   ├── attendee.py            # Atomic ticket booking, booking history, receipt, cancellation
│   ├── organizer.py           # Organizer Studio CRUD & sales reports
│   └── admin.py               # Admin dashboard, users, events, bookings, health & logs
├── static/
│   ├── css/styles.css         # Responsive modern sports-themed CSS3 design system
│   └── js/app.js              # Mobile nav, live price calculator, confirm dialogs
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── events.html
│   ├── event_detail.html
│   ├── auth/                  # login.html, register.html, profile.html
│   ├── attendee/              # bookings.html, booking_receipt.html
│   ├── organizer/             # dashboard.html, event_form.html, event_bookings.html
│   ├── admin/                 # dashboard.html, users.html, events.html, bookings.html, logs.html
│   └── errors/error.html
├── tests/
│   └── test_app.py            # Automated pytest suite with in-memory DynamoDB & SNS mocks
└── docs/
    ├── ER_Diagram.md          # Mermaid.js ER diagram, table schemas, GSIs, atomicity notes
    └── AWS_Setup_Guide.md     # IAM JSON policy, DynamoDB, SNS, EC2/Gunicorn/Nginx guide
```

---

## 5. Setup Instructions

### 5.1 Prerequisites
- Python 3.10+
- AWS CLI configured (locally) or IAM Role attached (on EC2), **or** DynamoDB Local for offline development.

### 5.2 Install Dependencies
```bash
git clone <your-repo-url>
cd sportsphere
python3 -m venv venv
source venv/bin/activate        # Windows PowerShell: .\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 5.3 Configure Environment Variables
```bash
cp .env.example .env
```

Edit `.env` with your environment settings:
| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `SECRET_KEY` | Yes (prod) | Ephemeral hex | Long random string used for Flask session & CSRF signing. |
| `AWS_REGION` | Yes | `us-east-1` | AWS Region for DynamoDB and SNS. |
| `SNS_TOPIC_ARN` | Optional* | `""` | ARN of the Amazon SNS topic for booking confirmation alerts. |
| `USERS_TABLE` | No | `SportSphere_Users` | DynamoDB users table name. |
| `EVENTS_TABLE` | No | `SportSphere_Events` | DynamoDB events table name. |
| `BOOKINGS_TABLE` | No | `SportSphere_Bookings` | DynamoDB bookings table name. |
| `DYNAMODB_ENDPOINT_URL` | No | `None` | Optional override for DynamoDB Local testing (e.g. `http://localhost:8000`). |
| `SESSION_COOKIE_SECURE` | Prod HTTPS | `false` | Set `true` when serving over HTTPS. |
| `MAX_TICKETS_PER_BOOKING` | No | `10` | Per-transaction ticket limit. |

*\*When `SNS_TOPIC_ARN` is empty, ticket bookings still succeed cleanly and SNS delivery is gracefully logged as `SKIPPED`.*

> **Security Note:** Do **not** add `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` to `.env` or source code in production. Boto3 resolves IAM Role credentials automatically.

### 5.4 Initialize & Seed Amazon DynamoDB
```bash
python db_init.py
```
Optional flags:
- `--skip-seed` — create tables and GSIs without demo data.
- `--region <aws-region>` — target a specific AWS region.
- `--endpoint-url http://localhost:8000` — initialize a local DynamoDB instance.

### 5.5 Run Locally
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your browser.

For full EC2 production deployment with **Gunicorn + systemd + Nginx**, see [`docs/AWS_Setup_Guide.md`](docs/AWS_Setup_Guide.md).

---

## 6. Demo Accounts (Seeded by `db_init.py`)

> These credentials are strictly for development, grading, and staging evaluation. Remove or rotate them before production use.

| Role | Email | Password |
| --- | --- | --- |
| **Administrator** | `admin@sportsphere.io` | `Admin@12345` |
| **Organizer** | `organizer@sportsphere.io` | `Organizer@12345` |
| **Attendee** | `alex.fan@sportsphere.io` | `Attendee@12345` |

---

## 7. Testing Steps

### 7.1 Automated Test Suite (`pytest`)
The test suite runs completely offline using an in-memory transactional DynamoDB fake and mocked SNS client. It verifies:
- Public pages, search/sport filtering, and `/health` JSON response.
- Registration, login, invalid password rejection, duplicate email protection, and logout.
- CSRF enforcement blocking forged POST requests without a valid session token.
- RBAC enforcement (attendees blocked from Organizer/Admin views; organizers blocked from other organizers' events).
- Atomic ticket booking, server-side total calculation, real-time seat decrement, oversell prevention, and cancellation seat restoration.
- Amazon SNS confirmation formatting and publish invocation (plus graceful handling when unconfigured or AWS credentials are missing).

Run:
```bash
pytest -v
```

### 7.2 Manual End-to-End Verification Checklist
1. **Health Check:** Visit `GET /health` and confirm DynamoDB tables are `ACTIVE` and SNS status is reported.
2. **Attendee Flow:** Sign in as `alex.fan@sportsphere.io` → filter events on `/events` → open an event → book 2 tickets → verify seat count drops by 2 immediately → confirm receipt page displays Booking ID → check subscribed SNS inbox for confirmation email → cancel the booking on `/bookings` and verify seat count is restored.
3. **Organizer Flow:** Sign in as `organizer@sportsphere.io` → open **Organizer Studio** → create a new event → confirm it appears on `/events` → verify you cannot edit another organizer's event (`403`) → inspect sales report after an attendee booking → delete test event.
4. **Admin Flow:** Sign in as `admin@sportsphere.io` → review KPI cards and AWS health widgets on `/admin/dashboard` → update a test user's role on `/admin/users` → verify activity entries appear under **Health & Logs** (`/admin/logs`).

---

## 8. Security Posture Summary
- **No Hardcoded Secrets:** Boto3 default credential chain + `.env` configuration.
- **CSRF Protection:** Constant-time (`hmac.compare_digest`) token verification on all mutating HTTP requests.
- **Password Security:** Salted hashing via Werkzeug (`generate_password_hash` / `check_password_hash`).
- **RBAC & Ownership Checks:** Server-side decorators (`@login_required`, `@role_required`) and per-event organizer ownership validation.
- **Safe Redirects & Headers:** Open-redirect protection plus `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `HttpOnly`, and `SameSite=Lax` cookies.
- **Server-Side Integrity:** Ticket totals and remaining seat checks are always computed authoritatively on the server inside DynamoDB transactions.

---

## 9. Related Documentation
- [`docs/ER_Diagram.md`](docs/ER_Diagram.md) — DynamoDB Entity-Relationship Diagram, GSIs, access patterns, and transaction design.
- [`docs/AWS_Setup_Guide.md`](docs/AWS_Setup_Guide.md) — IAM least-privilege policy JSON, DynamoDB/SNS setup, EC2 Ubuntu deployment, and Security Group rules.
