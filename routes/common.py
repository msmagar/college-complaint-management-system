import os
import re
import uuid
from datetime import datetime, timedelta
from functools import wraps

from flask import abort, current_app
from flask_login import current_user, login_required
from sqlalchemy import or_
from werkzeug.utils import secure_filename

from extensions import db
from models import (
    COMPLAINT_STATUSES,
    CategoryDepartmentMap,
    ComplaintAssignment,
    ComplaintHistory,
    Notification,
    User,
)

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
ALLOWED_FILE_EXTENSIONS = {"png", "jpg", "jpeg", "pdf", "txt", "doc", "docx"}

ROLE_HOME_ENDPOINT = {
    "student": "student.dashboard",
    "faculty": "student.dashboard",
    "staff": "staff.assigned_page",
    "admin": "admin.complaints_page",
    "authority": "admin.complaints_page",
}

PRIORITY_KEYWORDS = {
    "high": (
        "harassment",
        "violence",
        "urgent",
        "security",
        "unsafe",
        "fraud",
        "abuse",
        "fire",
    ),
    "medium": ("network", "system", "classroom", "hostel", "mess", "fee"),
}


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped_view(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped_view

    return decorator


def is_valid_email(email):
    return bool(email and EMAIL_PATTERN.match(email.strip()))


def normalize_text(value):
    if value is None:
        return ""
    return str(value).strip()


def to_int_or_none(value):
    try:
        if value in ("", None):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def save_attachment(file_storage):
    if not file_storage or not file_storage.filename:
        return None

    filename = secure_filename(file_storage.filename)
    if "." not in filename:
        return None

    extension = filename.rsplit(".", 1)[1].lower()
    if extension not in ALLOWED_FILE_EXTENSIONS:
        return None

    unique_name = f"{uuid.uuid4().hex}.{extension}"
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(upload_folder, exist_ok=True)
    full_path = os.path.join(upload_folder, unique_name)
    file_storage.save(full_path)
    return f"uploads/{unique_name}"


def suggest_priority(title, description):
    full_text = f"{normalize_text(title)} {normalize_text(description)}".lower()
    for keyword in PRIORITY_KEYWORDS["high"]:
        if keyword in full_text:
            return "high"
    for keyword in PRIORITY_KEYWORDS["medium"]:
        if keyword in full_text:
            return "medium"
    return "low"


def infer_department_id_from_category(category):
    normalized = normalize_text(category).lower()
    if not normalized:
        return None
    mapping = CategoryDepartmentMap.query.filter(
        db.func.lower(CategoryDepartmentMap.category) == normalized
    ).first()
    return mapping.department_id if mapping else None


def calculate_sla_due_at(priority):
    base = datetime.utcnow()
    if priority == "high":
        return base + timedelta(hours=24)
    if priority == "medium":
        return base + timedelta(hours=48)
    return base + timedelta(hours=72)


def transition_allowed_for_role(complaint, new_status, actor):
    if new_status not in COMPLAINT_STATUSES:
        return False, "Invalid status requested."

    if not complaint.can_transition_to(new_status):
        return False, f"Status transition from {complaint.status} to {new_status} is not allowed."

    if new_status == "resolved":
        is_assigned = (
            ComplaintAssignment.query.filter_by(
                complaint_id=complaint.complaint_id,
                is_active=True,
            ).first()
            is not None
        )
        if not is_assigned:
            return False, "Complaint cannot be resolved before assignment."

    role = actor.role
    if role in {"admin", "authority"}:
        return True, ""

    if role == "staff":
        if new_status in {"in_progress", "resolved", "rejected", "escalated"}:
            return True, ""
        return False, "Staff cannot set this status."

    return False, "You are not allowed to update complaint status."


def add_complaint_history(complaint_id, old_status, new_status, actor_id=None, note=None):
    db.session.add(
        ComplaintHistory(
            complaint_id=complaint_id,
            changed_by=actor_id,
            old_status=old_status,
            new_status=new_status,
            note=note,
        )
    )


def notify_users(user_ids, message, complaint_id=None):
    for uid in set(filter(None, user_ids)):
        db.session.add(
            Notification(
                user_id=uid,
                complaint_id=complaint_id,
                message=message,
                is_read=False,
            )
        )


def admin_and_authority_user_ids(department_id=None):
    query = User.query.filter(User.role.in_(("admin", "authority")), User.is_active.is_(True))
    if department_id:
        query = query.filter(
            or_(User.role == "admin", User.department_id == department_id)
        )
    return [row.user_id for row in query.all()]
