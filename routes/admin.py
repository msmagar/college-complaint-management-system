import csv
import io
from datetime import datetime, timedelta

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_, text
from sqlalchemy.orm import joinedload

from extensions import db
from models import Complaint, ComplaintAssignment, Department, EscalationLog, User
from routes.common import (
    calculate_sla_due_at,
    is_valid_email,
    normalize_text,
    notify_users,
    role_required,
    to_int_or_none,
    transition_allowed_for_role,
)

admin_bp = Blueprint("admin", __name__)
MANAGED_ROLES = ("student", "faculty", "staff", "authority", "admin")


def _scoped_complaints_query():
    query = Complaint.query.options(
        joinedload(Complaint.department),
        joinedload(Complaint.student),
        joinedload(Complaint.assignments).joinedload(ComplaintAssignment.staff),
    ).filter(Complaint.is_active.is_(True))

    if current_user.role == "authority":
        query = query.filter(Complaint.department_id == current_user.department_id)
    return query


def _scoped_staff_query():
    query = User.query.filter(User.role.in_(("staff", "authority")), User.is_active.is_(True))
    if current_user.role == "authority":
        query = query.filter(User.department_id == current_user.department_id)
    return query


def _apply_filters(query):
    status = normalize_text(request.args.get("status")).lower()
    priority = normalize_text(request.args.get("priority")).lower()
    department_id = to_int_or_none(request.args.get("department_id"))
    date_from = normalize_text(request.args.get("date_from"))
    date_to = normalize_text(request.args.get("date_to"))
    keyword = normalize_text(request.args.get("q"))

    if status:
        query = query.filter(Complaint.status == status)
    if priority:
        query = query.filter(Complaint.priority == priority)
    if department_id:
        query = query.filter(Complaint.department_id == department_id)
    if date_from:
        try:
            query = query.filter(Complaint.created_at >= datetime.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            query = query.filter(Complaint.created_at <= datetime.fromisoformat(f"{date_to} 23:59:59"))
        except ValueError:
            pass
    if keyword:
        like_pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                Complaint.title.ilike(like_pattern),
                Complaint.complaint_code.ilike(like_pattern),
                Complaint.category.ilike(like_pattern),
            )
        )
    return query


def _compute_summary(base_query):
    complaints = base_query.all()
    total = len(complaints)
    pending = sum(1 for c in complaints if c.status == "pending")
    assigned = sum(1 for c in complaints if c.status == "assigned")
    in_progress = sum(1 for c in complaints if c.status == "in_progress")
    resolved = sum(1 for c in complaints if c.status == "resolved")
    closed = sum(1 for c in complaints if c.status == "closed")
    high_priority = sum(1 for c in complaints if c.priority == "high" and c.status != "closed")
    overdue = sum(1 for c in complaints if c.is_overdue)

    avg_resolution = (
        db.session.query(
            func.avg(func.extract("epoch", Complaint.resolved_at - Complaint.created_at) / 3600.0)
        )
        .filter(
            Complaint.is_active.is_(True),
            Complaint.resolved_at.isnot(None),
            Complaint.complaint_id.in_([c.complaint_id for c in complaints] if complaints else [0]),
        )
        .scalar()
        or 0
    )

    now = datetime.utcnow()
    this_window_start = now - timedelta(days=30)
    previous_window_start = now - timedelta(days=60)
    this_month_count = sum(1 for c in complaints if c.created_at >= this_window_start)
    previous_month_count = sum(
        1
        for c in complaints
        if previous_window_start <= c.created_at < this_window_start
    )

    trend_symbol = "up" if this_month_count >= previous_month_count else "down"
    return {
        "total": total,
        "pending": pending,
        "assigned": assigned,
        "in_progress": in_progress,
        "resolved": resolved,
        "closed": closed,
        "high_priority": high_priority,
        "overdue": overdue,
        "avg_resolution_hours": round(float(avg_resolution), 2),
        "trend_symbol": trend_symbol,
        "trend_delta": abs(this_month_count - previous_month_count),
    }


def _validate_user_payload(name, email, role, password_required=True, password=""):
    if len(name) < 2:
        return "Name must be at least 2 characters."
    if not is_valid_email(email):
        return "Enter a valid email address."
    if role not in MANAGED_ROLES:
        return "Invalid role selected."
    if password_required and len(password) < 8:
        return "Password must be at least 8 characters."
    return None


@admin_bp.route("/complaints")
@role_required("admin", "authority")
def complaints_page():
    db.session.execute(text("SELECT auto_escalate_pending_complaints()"))
    db.session.commit()

    base_query = _scoped_complaints_query()
    filtered_query = _apply_filters(base_query)
    complaints = filtered_query.order_by(Complaint.created_at.desc()).all()

    departments = Department.query.order_by(Department.department_name.asc()).all()
    staff_users = _scoped_staff_query().order_by(User.name.asc()).all()
    summary = _compute_summary(base_query)

    return render_template(
        "admin/complaints.html",
        page_title="Complaint Management",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Admin Complaints", None)],
        complaints=complaints,
        departments=departments,
        staff_users=staff_users,
        summary=summary,
        filters=request.args,
    )


@admin_bp.route("/complaints/<int:complaint_id>/assign", methods=["POST"])
@role_required("admin", "authority")
def assign_complaint(complaint_id):
    complaint = Complaint.query.filter_by(complaint_id=complaint_id, is_active=True).first_or_404()
    staff_id = to_int_or_none(request.form.get("staff_id"))
    if not staff_id:
        flash("Please choose staff/authority user.", "danger")
        return redirect(url_for("admin.complaints_page"))

    staff = User.query.filter_by(user_id=staff_id, is_active=True).first()
    if not staff or staff.role not in {"staff", "authority"}:
        flash("Invalid assignee selected.", "danger")
        return redirect(url_for("admin.complaints_page"))

    if current_user.role == "authority":
        if complaint.department_id != current_user.department_id:
            flash("You can only assign complaints from your department.", "danger")
            return redirect(url_for("admin.complaints_page"))
        if staff.department_id != current_user.department_id:
            flash("You can only assign staff from your department.", "danger")
            return redirect(url_for("admin.complaints_page"))

    if complaint.status != "assigned" and not complaint.can_transition_to("assigned"):
        flash(f"Complaint cannot be assigned from current status ({complaint.status}).", "warning")
        return redirect(url_for("admin.complaints_page"))

    previous_assignments = ComplaintAssignment.query.filter_by(
        complaint_id=complaint.complaint_id,
        is_active=True,
    ).all()
    for previous in previous_assignments:
        previous.is_active = False
        previous.updated_at = datetime.utcnow()

    assignment = ComplaintAssignment(
        complaint_id=complaint.complaint_id,
        staff_id=staff.user_id,
        assigned_by=current_user.user_id,
        status="assigned",
        is_active=True,
    )
    complaint.status = "assigned"
    complaint.assigned_at = datetime.utcnow()
    complaint.last_status_change_at = datetime.utcnow()
    complaint.sla_due_at = complaint.sla_due_at or calculate_sla_due_at(complaint.priority)

    db.session.add(assignment)
    notify_users(
        [staff.user_id, complaint.student_id],
        f"Complaint {complaint.complaint_code or complaint.complaint_id} assigned to {staff.name}.",
        complaint_id=complaint.complaint_id,
    )
    db.session.commit()
    flash("Complaint assigned successfully.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@admin_bp.route("/complaints/<int:complaint_id>/status", methods=["POST"])
@role_required("admin", "authority")
def admin_update_status(complaint_id):
    complaint = Complaint.query.filter_by(complaint_id=complaint_id, is_active=True).first_or_404()
    new_status = normalize_text(request.form.get("status")).lower()
    reason = normalize_text(request.form.get("reason"))

    if current_user.role == "authority" and complaint.department_id != current_user.department_id:
        flash("Department restriction: cannot modify this complaint.", "danger")
        return redirect(url_for("admin.complaints_page"))

    allowed, message = transition_allowed_for_role(complaint, new_status, current_user)
    if not allowed:
        flash(message, "danger")
        return redirect(url_for("admin.complaints_page"))

    complaint.status = new_status
    complaint.last_status_change_at = datetime.utcnow()
    if new_status == "escalated":
        breach_hours = max(
            0.0,
            round((datetime.utcnow() - complaint.created_at).total_seconds() / 3600.0 - 72.0, 2),
        )
        db.session.add(
            EscalationLog(
                complaint_id=complaint.complaint_id,
                reason=reason or "Escalated by administration",
                escalated_by=current_user.user_id,
                sla_breach_hours=breach_hours,
            )
        )

    notify_users(
        [complaint.student_id],
        f"Complaint {complaint.complaint_code or complaint.complaint_id} moved to {new_status.replace('_', ' ')}.",
        complaint_id=complaint.complaint_id,
    )
    db.session.commit()
    flash("Complaint status updated.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@admin_bp.route("/users", methods=["GET"])
@role_required("admin")
def users_page():
    search_query = normalize_text(request.args.get("q"))
    role_filter = normalize_text(request.args.get("role")).lower()
    status_filter = normalize_text(request.args.get("active")).lower()

    query = User.query.options(joinedload(User.department))
    if search_query:
        like_pattern = f"%{search_query}%"
        query = query.filter(or_(User.name.ilike(like_pattern), User.email.ilike(like_pattern)))
    if role_filter in MANAGED_ROLES:
        query = query.filter(User.role == role_filter)
    if status_filter in {"active", "inactive"}:
        query = query.filter(User.is_active.is_(status_filter == "active"))

    users = query.order_by(User.created_at.desc()).all()
    return render_template(
        "admin/users.html",
        page_title="User Management",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Admin Users", None)],
        users=users,
        role_options=MANAGED_ROLES,
        filters=request.args,
    )


@admin_bp.route("/users/add", methods=["GET", "POST"])
@admin_bp.route("/users/new", methods=["GET", "POST"])
@role_required("admin")
def users_add():
    departments = Department.query.order_by(Department.department_name.asc()).all()
    if request.method == "POST":
        name = normalize_text(request.form.get("name"))
        email = normalize_text(request.form.get("email")).lower()
        password = request.form.get("password", "")
        role = normalize_text(request.form.get("role")).lower()
        department_id = to_int_or_none(request.form.get("department_id"))

        validation_error = _validate_user_payload(
            name=name,
            email=email,
            role=role,
            password_required=True,
            password=password,
        )
        if validation_error:
            flash(validation_error, "danger")
            return render_template(
                "admin/user_form.html",
                page_title="Add User",
                breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Add User", None)],
                form_mode="create",
                role_options=MANAGED_ROLES,
                departments=departments,
                form_values=request.form,
                user=None,
            )

        if User.query.filter_by(email=email).first():
            flash("Email already exists.", "danger")
            return render_template(
                "admin/user_form.html",
                page_title="Add User",
                breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Add User", None)],
                form_mode="create",
                role_options=MANAGED_ROLES,
                departments=departments,
                form_values=request.form,
                user=None,
            )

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
        flash("User created successfully.", "success")
        return redirect(url_for("admin.users_page"))

    return render_template(
        "admin/user_form.html",
        page_title="Add User",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Add User", None)],
        form_mode="create",
        role_options=MANAGED_ROLES,
        departments=departments,
        form_values={},
        user=None,
    )


@admin_bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def users_edit(user_id):
    user = User.query.get_or_404(user_id)
    departments = Department.query.order_by(Department.department_name.asc()).all()

    if request.method == "POST":
        name = normalize_text(request.form.get("name"))
        email = normalize_text(request.form.get("email")).lower()
        role = normalize_text(request.form.get("role")).lower()
        department_id = to_int_or_none(request.form.get("department_id"))
        is_active = normalize_text(request.form.get("is_active")).lower() == "true"
        new_password = request.form.get("new_password", "")

        validation_error = _validate_user_payload(
            name=name,
            email=email,
            role=role,
            password_required=False,
        )
        if validation_error:
            flash(validation_error, "danger")
            return render_template(
                "admin/user_form.html",
                page_title="Edit User",
                breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Edit User", None)],
                form_mode="edit",
                role_options=MANAGED_ROLES,
                departments=departments,
                form_values=request.form,
                user=user,
            )

        duplicate = User.query.filter(User.email == email, User.user_id != user.user_id).first()
        if duplicate:
            flash("Email already exists.", "danger")
            return render_template(
                "admin/user_form.html",
                page_title="Edit User",
                breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Edit User", None)],
                form_mode="edit",
                role_options=MANAGED_ROLES,
                departments=departments,
                form_values=request.form,
                user=user,
            )

        if user.user_id == current_user.user_id and not is_active:
            flash("You cannot deactivate your own account.", "danger")
            return redirect(url_for("admin.users_edit", user_id=user.user_id))

        if new_password and len(new_password) < 8:
            flash("New password must be at least 8 characters.", "danger")
            return redirect(url_for("admin.users_edit", user_id=user.user_id))

        user.name = name
        user.email = email
        user.role = role
        user.department_id = department_id
        user.is_active = is_active
        if new_password:
            user.set_password(new_password)

        db.session.commit()
        flash("User updated successfully.", "success")
        return redirect(url_for("admin.users_page"))

    return render_template(
        "admin/user_form.html",
        page_title="Edit User",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Users", "/admin/users"), ("Edit User", None)],
        form_mode="edit",
        role_options=MANAGED_ROLES,
        departments=departments,
        form_values={},
        user=user,
    )


@admin_bp.route("/users/<int:user_id>/soft-delete", methods=["POST"])
@role_required("admin")
def users_soft_delete(user_id):
    user = User.query.get_or_404(user_id)
    if user.user_id == current_user.user_id:
        flash("You cannot deactivate your own account.", "danger")
        return redirect(url_for("admin.users_page"))

    user.is_active = False
    db.session.commit()
    flash("User deactivated successfully.", "success")
    return redirect(url_for("admin.users_page"))


@admin_bp.route("/users/<int:user_id>/restore", methods=["POST"])
@role_required("admin")
def users_restore(user_id):
    user = User.query.get_or_404(user_id)
    user.is_active = True
    db.session.commit()
    flash("User restored successfully.", "success")
    return redirect(url_for("admin.users_page"))


@admin_bp.route("/departments/create", methods=["POST"])
@role_required("admin")
def departments_create():
    name = normalize_text(request.form.get("department_name"))
    email = normalize_text(request.form.get("email"))

    if len(name) < 2:
        flash("Department name is required.", "danger")
        return redirect(url_for("admin.users_page"))
    if email and not is_valid_email(email):
        flash("Department email is invalid.", "danger")
        return redirect(url_for("admin.users_page"))
    if Department.query.filter_by(department_name=name).first():
        flash("Department already exists.", "danger")
        return redirect(url_for("admin.users_page"))

    db.session.add(Department(department_name=name, email=email or None))
    db.session.commit()
    flash("Department created.", "success")
    return redirect(url_for("admin.users_page"))


@admin_bp.route("/reports")
@role_required("admin", "authority")
def reports_page():
    query = _apply_filters(_scoped_complaints_query())
    complaints = query.all()

    date_from = normalize_text(request.args.get("date_from"))
    date_to = normalize_text(request.args.get("date_to"))

    total = len(complaints)
    by_status = {}
    by_priority = {}
    by_department = {}

    for item in complaints:
        by_status[item.status] = by_status.get(item.status, 0) + 1
        by_priority[item.priority] = by_priority.get(item.priority, 0) + 1
        dept = item.department.department_name if item.department else "Unassigned"
        by_department[dept] = by_department.get(dept, 0) + 1

    avg_resolution_hours = (
        db.session.query(
            func.avg(func.extract("epoch", Complaint.resolved_at - Complaint.created_at) / 3600.0)
        )
        .filter(
            Complaint.is_active.is_(True),
            Complaint.resolved_at.isnot(None),
            Complaint.complaint_id.in_([c.complaint_id for c in complaints] if complaints else [0]),
        )
        .scalar()
        or 0
    )

    report_year = to_int_or_none(request.args.get("year")) or datetime.utcnow().year
    monthly_report = []
    try:
        monthly_report = db.session.execute(
            text("SELECT * FROM monthly_complaint_statistics(:year)"),
            {"year": report_year},
        ).mappings().all()
    except Exception:
        db.session.rollback()
        month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        for month in range(1, 13):
            rows = [
                item
                for item in complaints
                if item.created_at.year == report_year and item.created_at.month == month
            ]
            resolved_rows = [item for item in rows if item.resolved_at]
            avg_hours = 0.0
            if resolved_rows:
                avg_hours = round(
                    sum(
                        (item.resolved_at - item.created_at).total_seconds() / 3600.0
                        for item in resolved_rows
                    )
                    / len(resolved_rows),
                    2,
                )

            monthly_report.append(
                {
                    "month_no": month,
                    "month_name": month_names[month - 1],
                    "total_count": len(rows),
                    "pending_count": sum(1 for item in rows if item.status == "pending"),
                    "in_progress_count": sum(
                        1 for item in rows if item.status in {"assigned", "in_progress"}
                    ),
                    "resolved_count": sum(1 for item in rows if item.status == "resolved"),
                    "escalated_count": sum(1 for item in rows if item.status == "escalated"),
                    "closed_count": sum(1 for item in rows if item.status == "closed"),
                    "avg_resolution_hours": avg_hours,
                }
            )

    departments = Department.query.order_by(Department.department_name.asc()).all()

    return render_template(
        "admin/reports.html",
        page_title="Reports",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Admin Reports", None)],
        complaints=complaints,
        total=total,
        by_status=by_status,
        by_priority=by_priority,
        by_department=by_department,
        avg_resolution_hours=round(float(avg_resolution_hours), 2),
        monthly_report=monthly_report,
        departments=departments,
        filters=request.args,
        date_from=date_from,
        date_to=date_to,
    )


@admin_bp.route("/reports/export.csv")
@role_required("admin", "authority")
def reports_export_csv():
    query = _apply_filters(_scoped_complaints_query())
    complaints = query.order_by(Complaint.created_at.desc()).all()

    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(
        [
            "Complaint Code",
            "Title",
            "Category",
            "Priority",
            "Status",
            "Department",
            "Complainant",
            "Created At",
            "Aging Hours",
            "SLA Due",
            "Overdue",
        ]
    )
    for item in complaints:
        writer.writerow(
            [
                item.complaint_code,
                item.title,
                item.category,
                item.priority,
                item.status,
                item.department.department_name if item.department else "",
                item.student.name if item.student else "",
                item.created_at.isoformat(sep=" ", timespec="seconds"),
                item.aging_hours,
                item.sla_due_at.isoformat(sep=" ", timespec="seconds") if item.sla_due_at else "",
                "Yes" if item.is_overdue else "No",
            ]
        )

    csv_data = stream.getvalue()
    stream.close()
    filename = f"complaint_report_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
