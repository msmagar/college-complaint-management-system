# Enterprise College Complaint Management System

Production-ready Flask + PostgreSQL complaint workflow platform using multi-page architecture with minimal JavaScript UX enhancements.

## Stack
- Python 3.10+
- Flask, Flask-Login, Flask-Bcrypt, Flask-SQLAlchemy, Flask-WTF (CSRF)
- PostgreSQL + PL/pgSQL (functions and triggers)
- Jinja templates + modular enterprise CSS

## Architecture
Request flow follows PRG (Post/Redirect/Get):

`Browser -> Flask Route -> PostgreSQL Operation -> Redirect -> Updated Render`

No SPA/AJAX persistence is used. Critical updates always go through Flask POST routes and database transactions.

## Roles
- Student
- Faculty
- Staff
- Authority
- Admin

## Required Route Coverage
- `/dashboard`
- `/complaints/new`
- `/complaints/my`
- `/complaints/<id>`
- `/staff/assigned`
- `/admin/complaints`
- `/admin/users`
- `/admin/users/add`
- `/admin/users/<id>/edit`
- `/admin/reports`
- `/notifications`
- `/settings`

## Core Features
- Fixed sidebar + centered content container (`max-width: 1200px`)
- Responsive dashboard cards with `repeat(auto-fit, minmax(280px, 1fr))`
- Status badges (pending, in progress, resolved, rejected, escalated)
- Priority strips (high, medium, low) with CSS-only high-priority indicator
- Complaint lifecycle enforcement with backend + DB-level validation:
  - `pending -> assigned -> in_progress -> resolved -> closed`
  - auto escalation if pending for over 72 hours
  - reopen limit max 2
  - cannot resolve before assignment
- Trigger-based status history logging (`complaint_history`)
- Admin user management with separate pages:
  - list users
  - add user
  - edit user
  - soft delete/restore via `is_active`
- Minimal JavaScript only for UX:
  - sidebar collapse toggle
  - confirmation dialogs
  - flash auto-dismiss
  - character counter
  - submit loading indicator
  - optional dashboard count animation
- Flash alerts (success, warning, error) with CSS-only auto-fade

## Project Structure
```text
college_cms/
- app.py
- config.py
- extensions.py
- models.py
- routes/
  - auth.py
  - student.py
  - staff.py
  - admin.py
  - notifications.py
  - common.py
- templates/
  - layout/
    - base.html
    - sidebar.html
    - navbar.html
  - auth/
  - dashboard/
  - complaints/
  - admin/
  - errors/
- static/
  - css/
    - base.css
    - layout.css
    - components.css
  - uploads/
- database/
  - schema.sql
  - functions.sql
  - triggers.sql
  - seed.sql
- requirements.txt
```

## Database Highlights
- 3NF-oriented normalized schema
- Core tables:
  - `users`
  - `departments`
  - `complaints`
  - `complaint_assignments`
  - `feedback`
  - `notifications`
  - `complaint_history`
  - `audit_logs`
- PL/pgSQL includes:
  - complaint code generation
  - updated timestamp automation
  - status transition enforcement
  - status change history trigger
  - auto escalation routine
  - monthly reporting function

## Step-by-Step Run Instructions
1. Create a PostgreSQL database named `college_cms`.
2. Open terminal in `college_cms` folder.
3. Create and activate a virtual environment:
   - Windows PowerShell:
     - `python -m venv .venv`
     - `.venv\Scripts\Activate.ps1`
4. Install dependencies:
   - `pip install -r requirements.txt`
5. Configure environment:
   - Copy `.env.example` to `.env`
   - Set `DATABASE_URL` (example):
     - `postgresql+psycopg2://postgres:postgres@localhost:5432/college_cms`
   - Set a strong `SECRET_KEY`
6. Initialize schema/functions/triggers/seed:
   - `flask --app app.py init-db`
7. Start the server:
   - `python app.py`
8. Open browser:
   - `http://127.0.0.1:5000/auth/login`

## Seed Credentials
- Admin: `admin@college.edu / Password@123`
- Authority: `authority@college.edu / Password@123`
- Staff: `staff1@college.edu / Password@123`
- Student: `student1@college.edu / Password@123`
- Faculty: `faculty1@college.edu / Password@123`
