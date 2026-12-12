from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from extensions import db
from models import Department, User
from routes.common import ROLE_HOME_ENDPOINT, is_valid_email, normalize_text, to_int_or_none

auth_bp = Blueprint("auth", __name__)


def _landing_route_for_user(user):
    return ROLE_HOME_ENDPOINT.get(user.role, "student.dashboard")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for(_landing_route_for_user(current_user)))

    if request.method == "POST":
        email = normalize_text(request.form.get("email")).lower()
        password = request.form.get("password", "")

        if not is_valid_email(email) or not password:
            flash("Enter a valid email and password.", "danger")
            return render_template("auth/login.html")

        user = User.query.filter_by(email=email, is_active=True).first()
        if not user or not user.check_password(password):
            flash("Invalid credentials.", "danger")
            return render_template("auth/login.html")

        user.last_login = datetime.utcnow()
        db.session.commit()

        login_user(user, remember=False)
        session["last_activity"] = datetime.utcnow().timestamp()
        flash(f"Welcome back, {user.name}.", "success")
        return redirect(url_for(_landing_route_for_user(user)))

    return render_template("auth/login.html")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for(_landing_route_for_user(current_user)))

    departments = Department.query.order_by(Department.department_name.asc()).all()
    allowed_roles = ["student", "faculty", "staff"]

    if request.method == "POST":
        name = normalize_text(request.form.get("name"))
        email = normalize_text(request.form.get("email")).lower()
        password = request.form.get("password", "")
        role = normalize_text(request.form.get("role")).lower()
        department_id = to_int_or_none(request.form.get("department_id"))

        if len(name) < 2:
            flash("Name must be at least 2 characters.", "danger")
            return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)
        if not is_valid_email(email):
            flash("Enter a valid email address.", "danger")
            return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)
        if len(password) < 8:
            flash("Password must be at least 8 characters.", "danger")
            return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)
        if role not in allowed_roles:
            flash("Invalid role selected.", "danger")
            return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)
        if User.query.filter_by(email=email).first():
            flash("Email already exists.", "danger")
            return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)

        user = User(
            name=name,
            email=email,
            role=role,
            department_id=department_id,
            is_active=True,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash("Registration successful. Please login.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", departments=departments, allowed_roles=allowed_roles)


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
