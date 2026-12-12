from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from extensions import db
from models import Complaint, ComplaintAssignment
from routes.common import (
    admin_and_authority_user_ids,
    normalize_text,
    notify_users,
    role_required,
    to_int_or_none,
    transition_allowed_for_role,
)

staff_bp = Blueprint("staff", __name__)


@staff_bp.route("/assigned")
@role_required("staff")
def assigned_page():
    status_filter = normalize_text(request.args.get("status")).lower()
    query_text = normalize_text(request.args.get("q")).lower()

    assignments_query = (
        ComplaintAssignment.query.options(
            joinedload(ComplaintAssignment.complaint).joinedload(Complaint.department),
            joinedload(ComplaintAssignment.complaint).joinedload(Complaint.student),
        )
        .join(Complaint, Complaint.complaint_id == ComplaintAssignment.complaint_id)
        .filter(
            ComplaintAssignment.staff_id == current_user.user_id,
            ComplaintAssignment.is_active.is_(True),
            Complaint.is_active.is_(True),
        )
    )

    if status_filter:
        assignments_query = assignments_query.filter(Complaint.status == status_filter)
    if query_text:
        like_pattern = f"%{query_text}%"
        assignments_query = assignments_query.filter(
            or_(Complaint.title.ilike(like_pattern), Complaint.complaint_code.ilike(like_pattern))
        )

    assignments = assignments_query.order_by(Complaint.created_at.desc()).all()
    workload_total = len(assignments)
    overdue_count = sum(1 for a in assignments if a.complaint.is_overdue)
    high_priority_count = sum(1 for a in assignments if a.complaint.priority == "high")
    open_count = sum(1 for a in assignments if a.complaint.status not in {"closed", "rejected"})

    return render_template(
        "dashboard/staff_assigned.html",
        page_title="Assigned Complaints",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Assigned", None)],
        assignments=assignments,
        workload_total=workload_total,
        overdue_count=overdue_count,
        high_priority_count=high_priority_count,
        open_count=open_count,
        status_filter=status_filter,
        q=query_text,
    )


@staff_bp.route("/assigned/<int:complaint_id>/status", methods=["POST"])
@role_required("staff")
def quick_status_update(complaint_id):
    assignment = (
        ComplaintAssignment.query.options(joinedload(ComplaintAssignment.complaint))
        .filter_by(
            complaint_id=complaint_id,
            staff_id=current_user.user_id,
            is_active=True,
        )
        .order_by(ComplaintAssignment.assigned_at.desc())
        .first()
    )
    if not assignment:
        flash("Complaint not assigned to you.", "danger")
        return redirect(url_for("staff.assigned_page"))

    complaint = assignment.complaint
    new_status = normalize_text(request.form.get("status")).lower()
    note = normalize_text(request.form.get("response"))

    allowed, reason = transition_allowed_for_role(complaint, new_status, current_user)
    if not allowed:
        flash(reason, "danger")
        return redirect(url_for("staff.assigned_page"))

    complaint.status = new_status
    complaint.last_status_change_at = datetime.utcnow()
    assignment.status = new_status
    assignment.updated_at = datetime.utcnow()
    if note:
        assignment.response = f"{assignment.response}\n{note}" if assignment.response else note

    notify_users(
        [complaint.student_id] + admin_and_authority_user_ids(complaint.department_id),
        f"Complaint {complaint.complaint_code or complaint.complaint_id} moved to {new_status.replace('_', ' ')}.",
        complaint_id=complaint.complaint_id,
    )

    db.session.commit()
    flash("Status updated successfully.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@staff_bp.route("/assigned/bulk-update", methods=["POST"])
@role_required("staff")
def bulk_update_status():
    assignment_ids = request.form.getlist("assignment_ids")
    new_status = normalize_text(request.form.get("bulk_status")).lower()
    note = normalize_text(request.form.get("bulk_note"))

    valid_ids = []
    for raw in assignment_ids:
        value = to_int_or_none(raw)
        if value:
            valid_ids.append(value)

    if not valid_ids:
        flash("Select at least one complaint to update.", "warning")
        return redirect(url_for("staff.assigned_page"))

    assignments = (
        ComplaintAssignment.query.options(joinedload(ComplaintAssignment.complaint))
        .filter(
            ComplaintAssignment.assignment_id.in_(valid_ids),
            ComplaintAssignment.staff_id == current_user.user_id,
            ComplaintAssignment.is_active.is_(True),
        )
        .all()
    )

    updated_count = 0
    for assignment in assignments:
        complaint = assignment.complaint
        allowed, _ = transition_allowed_for_role(complaint, new_status, current_user)
        if not allowed:
            continue

        complaint.status = new_status
        complaint.last_status_change_at = datetime.utcnow()
        assignment.status = new_status
        assignment.updated_at = datetime.utcnow()
        if note:
            assignment.response = f"{assignment.response}\n{note}" if assignment.response else note
        notify_users(
            [complaint.student_id],
            f"Complaint {complaint.complaint_code or complaint.complaint_id} updated to {new_status.replace('_', ' ')}.",
            complaint_id=complaint.complaint_id,
        )
        updated_count += 1

    db.session.commit()
    if updated_count == 0:
        flash("No complaints were updated due to transition restrictions.", "warning")
    else:
        flash(f"Updated {updated_count} complaint(s).", "success")
    return redirect(url_for("staff.assigned_page"))
