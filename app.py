import os
from datetime import datetime, timedelta
from pathlib import Path

import click
from flask import Flask, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, logout_user
from sqlalchemy import text

from config import Config
from extensions import bcrypt, csrf, db, login_manager
from models import Complaint, Notification, User
from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.notifications import notifications_bp
from routes.staff import staff_bp
from routes.student import student_bp


def default_home_route_for_role(role):
    if role in {"admin", "authority"}:
        return "admin.complaints_page"
    if role == "staff":
        return "staff.assigned_page"
    return "student.dashboard"


def derive_nav_section(path, role):
    if path.startswith("/notifications"):
        return "notifications"
    if path.startswith("/settings"):
        return "settings"

    if role in {"admin", "authority"}:
        if path.startswith("/admin/reports"):
            return "admin_reports"
        if path.startswith("/admin/users/add") or path.startswith("/admin/users/new"):
            return "admin_user_add"
        if path.startswith("/admin/users"):
            return "admin_users"
        if path.startswith("/admin/complaints") or path.startswith("/complaints/") or path == "/dashboard":
            return "admin_complaints"
        return "dashboard"

    if role == "staff":
        if path.startswith("/staff/assigned") or path.startswith("/complaints/") or path == "/dashboard":
            return "staff_assigned"
        return "dashboard"

    if path.startswith("/complaints/new"):
        return "complaint_new"
    if path.startswith("/complaints/my") or path.startswith("/complaints/"):
        return "complaints_my"
    if path == "/dashboard":
        return "dashboard"
    return "dashboard"


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    bcrypt.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.filter_by(user_id=int(user_id), is_active=True).first()

    @app.before_request
    def enforce_security_policies():
        if not current_user.is_authenticated:
            return

        session.permanent = True
        now_ts = datetime.utcnow().timestamp()
        last_activity = session.get("last_activity")
        timeout_seconds = app.permanent_session_lifetime.total_seconds()

        if last_activity and (now_ts - last_activity) > timeout_seconds:
            logout_user()
            session.clear()
            flash("Session timed out. Please login again.", "warning")
            return redirect(url_for("auth.login"))

        session["last_activity"] = now_ts
        db.session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(current_user.user_id)},
        )

    @app.context_processor
    def inject_layout_context():
        unread_count = 0
        new_complaint_count = 0
        if current_user.is_authenticated:
            unread_count = (
                Notification.query.filter_by(user_id=current_user.user_id, is_read=False).count()
            )
            if current_user.role in {"student", "faculty"}:
                new_complaint_count = Complaint.query.filter(
                    Complaint.student_id == current_user.user_id,
                    Complaint.is_active.is_(True),
                    Complaint.created_at >= datetime.utcnow() - timedelta(hours=24),
                ).count()
            elif current_user.role in {"admin", "authority"}:
                new_query = Complaint.query.filter(
                    Complaint.is_active.is_(True),
                    Complaint.created_at >= datetime.utcnow() - timedelta(hours=24),
                )
                if current_user.role == "authority":
                    new_query = new_query.filter(Complaint.department_id == current_user.department_id)
                new_complaint_count = new_query.count()

        return {
            "now_year": datetime.utcnow().year,
            "unread_notification_count": unread_count,
            "current_path": request.path,
            "new_complaint_count": new_complaint_count,
            "ui_theme": session.get("ui_theme", "light"),
            "nav_section": (
                derive_nav_section(request.path, current_user.role)
                if current_user.is_authenticated
                else ""
            ),
        }

    @app.route("/")
    def index():
        if current_user.is_authenticated:
            return redirect(url_for(default_home_route_for_role(current_user.role)))
        return redirect(url_for("auth.login"))

    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(student_bp)
    app.register_blueprint(staff_bp, url_prefix="/staff")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(notifications_bp)

    @app.cli.command("init-db")
    @click.option("--with-seed/--no-seed", default=True, help="Apply seed data after schema setup.")
    def init_db(with_seed):
        script_order = ["schema.sql", "functions.sql", "triggers.sql"]
        if with_seed:
            script_order.append("seed.sql")

        database_dir = Path(app.root_path) / "database"
        connection = db.engine.raw_connection()
        cursor = connection.cursor()
        try:
            for filename in script_order:
                file_path = database_dir / filename
                sql = file_path.read_text(encoding="utf-8")
                cursor.execute(sql)
                connection.commit()
                click.echo(f"Applied {filename}")
            click.echo("Database initialization complete.")
        except Exception as exc:
            connection.rollback()
            raise click.ClickException(f"Database initialization failed: {exc}") from exc
        finally:
            cursor.close()
            connection.close()

    @app.cli.command("run-escalation")
    def run_escalation():
        escalated = db.session.execute(text("SELECT auto_escalate_pending_complaints()")).scalar() or 0
        db.session.commit()
        click.echo(f"Escalated complaints: {int(escalated)}")

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_err):
        return render_template("errors/500.html"), 500

    return app


if __name__ == "__main__":
    flask_app = create_app()
    flask_app.run(debug=True)
