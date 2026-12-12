from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from extensions import db
from models import (
    CategoryDepartmentMap,
    Complaint,
    ComplaintAssignment,
    Feedback,
)
from routes.common import (
    ROLE_HOME_ENDPOINT,
    add_complaint_history,
    admin_and_authority_user_ids,
    calculate_sla_due_at,
    infer_department_id_from_category,
    normalize_text,
    notify_users,
    role_required,
    save_attachment,
    suggest_priority,
    to_int_or_none,
)

student_bp = Blueprint("student", __name__)


def _redirect_non_student_roles():
    if current_user.role in {"admin", "authority", "staff"}:
        return redirect(url_for(ROLE_HOME_ENDPOINT.get(current_user.role)))
    return None


def _complaint_accessible_to_current_user(complaint):
    if current_user.role in {"admin", "authority"}:
        return True
    if current_user.role == "staff":
        assigned = (
            ComplaintAssignment.query.filter_by(
                complaint_id=complaint.complaint_id,
                staff_id=current_user.user_id,
                is_active=True,
            ).first()
        )
        return assigned is not None
    return complaint.student_id == current_user.user_id


@student_bp.route("/dashboard")
@login_required
def dashboard():
    redirected = _redirect_non_student_roles()
    if redirected:
        return redirected

    my_complaints_query = Complaint.query.filter_by(
        student_id=current_user.user_id,
        is_active=True,
        is_draft=False,
    )
    summary_counts = (
        db.session.query(Complaint.status, func.count(Complaint.complaint_id))
        .filter(
            Complaint.student_id == current_user.user_id,
            Complaint.is_active.is_(True),
            Complaint.is_draft.is_(False),
        )
        .group_by(Complaint.status)
        .all()
    )
    summary = {row[0]: row[1] for row in summary_counts}
    total = sum(summary.values())
    resolved_count = summary.get("resolved", 0) + summary.get("closed", 0)
    resolution_rate = round((resolved_count / total) * 100, 1) if total else 0
    high_priority_count = my_complaints_query.filter(Complaint.priority == "high").count()
    overdue_count = sum(1 for item in my_complaints_query.all() if item.is_overdue)

    avg_resolution = (
        db.session.query(
            func.avg(func.extract("epoch", Complaint.resolved_at - Complaint.created_at) / 3600.0)
        )
        .filter(
            Complaint.student_id == current_user.user_id,
            Complaint.resolved_at.isnot(None),
            Complaint.is_active.is_(True),
        )
        .scalar()
        or 0
    )

    latest_complaints = (
        my_complaints_query.options(joinedload(Complaint.department))
        .order_by(Complaint.created_at.desc())
        .limit(8)
        .all()
    )

    return render_template(
        "dashboard/index.html",
        page_title="Dashboard",
        breadcrumbs=[("Dashboard", None)],
        summary=summary,
        total_complaints=total,
        resolution_rate=resolution_rate,
        high_priority_count=high_priority_count,
        overdue_count=overdue_count,
        avg_resolution_hours=round(float(avg_resolution), 2),
        latest_complaints=latest_complaints,
    )


@student_bp.route("/complaints/new", methods=["GET", "POST"])
@role_required("student", "faculty")
def complaint_new():
    categories = [row.category for row in CategoryDepartmentMap.query.order_by(CategoryDepartmentMap.category.asc()).all()]
    draft_id = to_int_or_none(request.args.get("draft_id"))
    editing_draft = None
    if draft_id:
        editing_draft = Complaint.query.filter_by(
            complaint_id=draft_id,
            student_id=current_user.user_id,
            is_draft=True,
            is_active=True,
        ).first()

    if request.method == "POST":
        mode = normalize_text(request.form.get("mode")).lower()
        complaint_id = to_int_or_none(request.form.get("complaint_id"))
        title = normalize_text(request.form.get("title"))
        description = normalize_text(request.form.get("description"))
        category = normalize_text(request.form.get("category"))
        priority = normalize_text(request.form.get("priority")).lower()
        attachment = request.files.get("attachment")

        is_draft = mode == "save_draft"
        if not is_draft:
            if len(title) < 5:
                flash("Title must be at least 5 characters.", "danger")
                return redirect(url_for("student.complaint_new", draft_id=complaint_id or ""))
            if len(description) < 10:
                flash("Description must be at least 10 characters.", "danger")
                return redirect(url_for("student.complaint_new", draft_id=complaint_id or ""))

        if priority not in {"low", "medium", "high"}:
            priority = suggest_priority(title, description)
        if not category:
            category = "general"

        attachment_path = save_attachment(attachment)
        if attachment and attachment.filename and not attachment_path:
            flash("Unsupported attachment type.", "danger")
            return redirect(url_for("student.complaint_new", draft_id=complaint_id or ""))

        department_id = infer_department_id_from_category(category)
        target = None
        if complaint_id:
            target = Complaint.query.filter_by(
                complaint_id=complaint_id,
                student_id=current_user.user_id,
                is_active=True,
                is_draft=True,
            ).first()

        if target:
            target.title = title or target.title
            target.description = description or target.description
            target.category = category
            target.priority = priority
            target.department_id = department_id
            target.is_draft = is_draft
            target.updated_at = datetime.utcnow()
            if not is_draft:
                target.sla_due_at = calculate_sla_due_at(priority)
                target.status = "pending"
                target.is_draft = False
                add_complaint_history(
                    target.complaint_id,
                    old_status=None,
                    new_status="pending",
                    actor_id=current_user.user_id,
                    note="Complaint submitted from draft",
                )
                notify_users(
                    admin_and_authority_user_ids(target.department_id),
                    f"New complaint submitted: {target.title}",
                    complaint_id=target.complaint_id,
                )
        else:
            target = Complaint(
                title=title or "Draft Complaint",
                description=description or "Draft in progress",
                category=category,
                priority=priority,
                student_id=current_user.user_id,
                department_id=department_id,
                attachment_path=attachment_path,
                is_draft=is_draft,
                status="pending",
                sla_due_at=calculate_sla_due_at(priority),
                is_active=True,
            )
            db.session.add(target)
            db.session.flush()
            if not is_draft:
                add_complaint_history(
                    target.complaint_id,
                    old_status=None,
                    new_status="pending",
                    actor_id=current_user.user_id,
                    note="Complaint submitted",
                )
                notify_users(
                    admin_and_authority_user_ids(target.department_id),
                    f"New complaint submitted: {target.title}",
                    complaint_id=target.complaint_id,
                )

        db.session.commit()
        if is_draft:
            flash("Draft saved successfully.", "success")
            return redirect(url_for("student.complaint_new", draft_id=target.complaint_id))

        flash("Complaint submitted successfully.", "success")
        return redirect(url_for("student.complaint_detail", complaint_id=target.complaint_id, created="1"))

    return render_template(
        "complaints/new.html",
        page_title="New Complaint",
        breadcrumbs=[("Dashboard", "/dashboard"), ("New Complaint", None)],
        categories=categories,
        editing_draft=editing_draft,
    )


@student_bp.route("/complaints/my")
@role_required("student", "faculty")
def complaints_my():
    status_filter = normalize_text(request.args.get("status")).lower()
    search_query = normalize_text(request.args.get("q")).lower()

    query = Complaint.query.options(joinedload(Complaint.department)).filter(
        Complaint.student_id == current_user.user_id,
        Complaint.is_active.is_(True),
    )
    if status_filter:
        query = query.filter(Complaint.status == status_filter)
    if search_query:
        like_pattern = f"%{search_query}%"
        query = query.filter(
            or_(Complaint.title.ilike(like_pattern), Complaint.complaint_code.ilike(like_pattern))
        )

    complaints = query.order_by(Complaint.created_at.desc()).all()
    return render_template(
        "complaints/my.html",
        page_title="My Complaints",
        breadcrumbs=[("Dashboard", "/dashboard"), ("My Complaints", None)],
        complaints=complaints,
        status_filter=status_filter,
        q=search_query,
    )


@student_bp.route("/complaints/<int:complaint_id>")
@login_required
def complaint_detail(complaint_id):
    complaint = Complaint.query.options(
        joinedload(Complaint.department),
        joinedload(Complaint.student),
        joinedload(Complaint.feedback),
    ).filter_by(complaint_id=complaint_id, is_active=True).first_or_404()

    if not _complaint_accessible_to_current_user(complaint):
        abort(403)

    assignments = (
        ComplaintAssignment.query.options(joinedload(ComplaintAssignment.staff))
        .filter_by(complaint_id=complaint.complaint_id)
        .order_by(ComplaintAssignment.assigned_at.asc())
        .all()
    )
    history = (
        complaint.history_entries
        if complaint.history_entries
        else []
    )
    history = sorted(history, key=lambda item: item.changed_at)

    if current_user.role in {"admin", "authority"}:
        breadcrumbs = [
            ("Admin Complaints", url_for("admin.complaints_page")),
            (complaint.complaint_code or str(complaint.complaint_id), None),
        ]
    elif current_user.role == "staff":
        breadcrumbs = [
            ("Assigned Work", url_for("staff.assigned_page")),
            (complaint.complaint_code or str(complaint.complaint_id), None),
        ]
    else:
        breadcrumbs = [
            ("Dashboard", "/dashboard"),
            ("My Complaints", "/complaints/my"),
            (complaint.complaint_code or str(complaint.complaint_id), None),
        ]

    return render_template(
        "complaints/detail.html",
        page_title="Complaint Details",
        breadcrumbs=breadcrumbs,
        complaint=complaint,
        assignments=assignments,
        history=history,
    )


@student_bp.route("/complaints/<int:complaint_id>/edit", methods=["POST"])
@role_required("student", "faculty")
def complaint_edit(complaint_id):
    complaint = Complaint.query.filter_by(
        complaint_id=complaint_id,
        student_id=current_user.user_id,
        is_active=True,
    ).first_or_404()
    if not complaint.can_edit_by_owner():
        flash("Complaint can no longer be edited after assignment.", "warning")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))

    title = normalize_text(request.form.get("title"))
    description = normalize_text(request.form.get("description"))
    category = normalize_text(request.form.get("category"))
    priority = normalize_text(request.form.get("priority")).lower()
    attachment = request.files.get("attachment")

    if len(title) < 5 or len(description) < 10:
        flash("Title/description are too short.", "danger")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))

    if priority not in {"low", "medium", "high"}:
        priority = suggest_priority(title, description)
    department_id = infer_department_id_from_category(category)

    complaint.title = title
    complaint.description = description
    complaint.category = category
    complaint.priority = priority
    complaint.department_id = department_id
    complaint.sla_due_at = calculate_sla_due_at(priority)

    attachment_path = save_attachment(attachment)
    if attachment and attachment.filename and not attachment_path:
        flash("Unsupported attachment type.", "danger")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))
    if attachment_path:
        complaint.attachment_path = attachment_path

    db.session.commit()
    flash("Complaint updated successfully.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@student_bp.route("/complaints/<int:complaint_id>/delete", methods=["POST"])
@role_required("student", "faculty")
def complaint_soft_delete(complaint_id):
    complaint = Complaint.query.filter_by(
        complaint_id=complaint_id,
        student_id=current_user.user_id,
        is_active=True,
    ).first_or_404()
    if not complaint.can_edit_by_owner() and not complaint.is_draft:
        flash("Only pending/unassigned complaints can be deleted.", "warning")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))

    complaint.is_active = False
    db.session.commit()
    flash("Complaint removed from active list.", "info")
    return redirect(url_for("student.complaints_my"))


@student_bp.route("/complaints/<int:complaint_id>/feedback", methods=["POST"])
@role_required("student", "faculty")
def complaint_feedback(complaint_id):
    complaint = Complaint.query.filter_by(
        complaint_id=complaint_id,
        student_id=current_user.user_id,
        is_active=True,
    ).first_or_404()
    if complaint.status not in {"resolved", "closed"}:
        flash("Feedback is available after resolution.", "warning")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))

    rating = to_int_or_none(request.form.get("rating"))
    satisfaction_meter = to_int_or_none(request.form.get("satisfaction_meter"))
    comments = normalize_text(request.form.get("comments"))

    if not rating or rating < 1 or rating > 5:
        flash("Rating must be between 1 and 5.", "danger")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))
    if satisfaction_meter is None or satisfaction_meter < 0 or satisfaction_meter > 100:
        satisfaction_meter = 80

    existing = Feedback.query.filter_by(complaint_id=complaint.complaint_id).first()
    if existing:
        existing.rating = rating
        existing.satisfaction_meter = satisfaction_meter
        existing.comments = comments or None
    else:
        db.session.add(
            Feedback(
                complaint_id=complaint.complaint_id,
                rating=rating,
                satisfaction_meter=satisfaction_meter,
                comments=comments or None,
            )
        )

    notify_users(
        admin_and_authority_user_ids(complaint.department_id),
        f"Feedback received for complaint {complaint.complaint_code or complaint.complaint_id}.",
        complaint_id=complaint.complaint_id,
    )
    db.session.commit()
    flash("Feedback submitted successfully.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@student_bp.route("/complaints/<int:complaint_id>/reopen", methods=["POST"])
@role_required("student", "faculty")
def complaint_reopen(complaint_id):
    complaint = Complaint.query.filter_by(
        complaint_id=complaint_id,
        student_id=current_user.user_id,
        is_active=True,
    ).first_or_404()

    if not complaint.can_reopen():
        flash("Reopen limit reached or complaint is not eligible.", "danger")
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))

    complaint.status = "pending"
    complaint.reopen_count += 1
    complaint.sla_due_at = calculate_sla_due_at(complaint.priority)
    complaint.closed_at = None
    complaint.resolved_at = None
    complaint.last_status_change_at = datetime.utcnow()
    notify_users(
        admin_and_authority_user_ids(complaint.department_id),
        f"Complaint reopened by {current_user.name}: {complaint.complaint_code or complaint.complaint_id}",
        complaint_id=complaint.complaint_id,
    )
    db.session.commit()
    flash("Complaint reopened successfully.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.complaint_id))


@student_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings_page():
    if request.method == "POST":
        display_name = normalize_text(request.form.get("name"))
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")

        if display_name and len(display_name) >= 2:
            current_user.name = display_name

        if new_password:
            if not current_user.check_password(current_password):
                flash("Current password is incorrect.", "danger")
                return redirect(url_for("student.settings_page"))
            if len(new_password) < 8:
                flash("New password must be at least 8 characters.", "danger")
                return redirect(url_for("student.settings_page"))
            current_user.set_password(new_password)

        session["ui_theme"] = "light"
        db.session.commit()
        flash("Settings updated successfully.", "success")
        return redirect(url_for("student.settings_page"))

    return render_template(
        "dashboard/settings.html",
        page_title="Settings",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Settings", None)],
        current_theme=session.get("ui_theme", "light"),
    )
