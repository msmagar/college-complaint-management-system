from datetime import datetime, timedelta

from flask_login import UserMixin
from sqlalchemy import JSON, text

from extensions import bcrypt, db

USER_ROLES = ("student", "faculty", "staff", "admin", "authority")
PRIORITY_LEVELS = ("low", "medium", "high")
COMPLAINT_STATUSES = (
    "pending",
    "assigned",
    "in_progress",
    "resolved",
    "rejected",
    "escalated",
    "closed",
)

STATUS_TRANSITIONS = {
    "pending": {"assigned", "escalated", "rejected"},
    "assigned": {"in_progress", "escalated", "rejected"},
    "in_progress": {"resolved", "escalated", "rejected"},
    "escalated": {"assigned", "in_progress", "resolved", "rejected"},
    "resolved": {"closed"},
    "rejected": {"closed"},
    "closed": set(),
}


class Department(db.Model):
    __tablename__ = "departments"

    department_id = db.Column(db.Integer, primary_key=True)
    department_name = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    users = db.relationship("User", back_populates="department", lazy=True)
    complaints = db.relationship("Complaint", back_populates="department", lazy=True)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('student','faculty','staff','admin','authority')",
            name="chk_user_role",
        ),
    )

    user_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.Text, nullable=False)
    role = db.Column(db.String(20), nullable=False)
    department_id = db.Column(
        db.Integer, db.ForeignKey("departments.department_id", ondelete="SET NULL")
    )
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    last_login = db.Column(db.DateTime)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)

    department = db.relationship("Department", back_populates="users")
    submitted_complaints = db.relationship(
        "Complaint",
        back_populates="student",
        foreign_keys="Complaint.student_id",
        lazy=True,
    )
    assigned_complaints = db.relationship(
        "ComplaintAssignment",
        back_populates="staff",
        foreign_keys="ComplaintAssignment.staff_id",
        lazy=True,
    )
    assigned_by_actions = db.relationship(
        "ComplaintAssignment",
        foreign_keys="ComplaintAssignment.assigned_by",
        lazy=True,
    )
    notifications = db.relationship("Notification", back_populates="user", lazy=True)

    @property
    def id(self):
        return self.user_id

    def get_id(self):
        return str(self.user_id)

    def set_password(self, password):
        self.password_hash = bcrypt.generate_password_hash(password).decode("utf-8")

    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)


class CategoryDepartmentMap(db.Model):
    __tablename__ = "category_department_map"

    category = db.Column(db.String(100), primary_key=True)
    department_id = db.Column(
        db.Integer,
        db.ForeignKey("departments.department_id", ondelete="CASCADE"),
        nullable=False,
    )
    department = db.relationship("Department", lazy=True)


class Complaint(db.Model):
    __tablename__ = "complaints"
    __table_args__ = (
        db.CheckConstraint(
            "priority IN ('low','medium','high')",
            name="chk_complaint_priority",
        ),
        db.CheckConstraint(
            "status IN ('pending','assigned','in_progress','resolved','rejected','escalated','closed')",
            name="chk_complaint_status",
        ),
    )

    complaint_id = db.Column(db.Integer, primary_key=True)
    complaint_code = db.Column(db.String(20), unique=True, index=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(100))
    priority = db.Column(db.String(10), nullable=False, default="medium")
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    student_id = db.Column(
        db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=False
    )
    department_id = db.Column(
        db.Integer, db.ForeignKey("departments.department_id", ondelete="SET NULL")
    )
    attachment_path = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    last_status_change_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    assigned_at = db.Column(db.DateTime)
    resolved_at = db.Column(db.DateTime)
    closed_at = db.Column(db.DateTime)
    sla_due_at = db.Column(db.DateTime)
    reopen_count = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    is_draft = db.Column(db.Boolean, nullable=False, default=False)

    student = db.relationship(
        "User", back_populates="submitted_complaints", foreign_keys=[student_id]
    )
    department = db.relationship("Department", back_populates="complaints")
    assignments = db.relationship(
        "ComplaintAssignment",
        back_populates="complaint",
        lazy=True,
        cascade="all, delete-orphan",
    )
    feedback = db.relationship(
        "Feedback",
        back_populates="complaint",
        uselist=False,
        cascade="all, delete-orphan",
    )
    history_entries = db.relationship(
        "ComplaintHistory",
        back_populates="complaint",
        lazy=True,
        cascade="all, delete-orphan",
    )
    escalations = db.relationship(
        "EscalationLog",
        back_populates="complaint",
        lazy=True,
        cascade="all, delete-orphan",
    )

    @property
    def is_new(self):
        return (datetime.utcnow() - self.created_at) <= timedelta(hours=24)

    @property
    def aging_hours(self):
        return int((datetime.utcnow() - self.created_at).total_seconds() // 3600)

    @property
    def is_overdue(self):
        if not self.sla_due_at:
            return False
        if self.status in {"resolved", "closed", "rejected"}:
            return False
        return datetime.utcnow() > self.sla_due_at

    @property
    def active_assignment(self):
        active_items = [item for item in self.assignments if item.is_active]
        if not active_items:
            return None
        active_items.sort(key=lambda item: item.assigned_at or datetime.min, reverse=True)
        return active_items[0]

    def can_transition_to(self, new_status):
        if new_status not in COMPLAINT_STATUSES:
            return False
        if new_status == self.status:
            return True
        return new_status in STATUS_TRANSITIONS.get(self.status, set())

    def can_edit_by_owner(self):
        return self.status == "pending" and not self.assignments

    def can_reopen(self):
        return self.status in {"resolved", "rejected", "closed"} and self.reopen_count < 2

    @classmethod
    def auto_escalate_pending_complaints(cls):
        escalated_count = db.session.execute(
            text("SELECT auto_escalate_pending_complaints()")
        ).scalar() or 0
        db.session.commit()
        return int(escalated_count)


class ComplaintAssignment(db.Model):
    __tablename__ = "complaint_assignments"

    assignment_id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.complaint_id", ondelete="CASCADE"), nullable=False
    )
    staff_id = db.Column(
        db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=False
    )
    assigned_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    assigned_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    response = db.Column(db.Text)
    status = db.Column(db.String(20), default="assigned")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    complaint = db.relationship("Complaint", back_populates="assignments")
    staff = db.relationship("User", back_populates="assigned_complaints", foreign_keys=[staff_id])
    assigner = db.relationship("User", foreign_keys=[assigned_by])


class Feedback(db.Model):
    __tablename__ = "feedback"
    __table_args__ = (
        db.CheckConstraint("rating BETWEEN 1 AND 5", name="chk_feedback_rating"),
        db.CheckConstraint(
            "satisfaction_meter BETWEEN 0 AND 100", name="chk_feedback_satisfaction_meter"
        ),
    )

    feedback_id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer,
        db.ForeignKey("complaints.complaint_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    rating = db.Column(db.Integer, nullable=False)
    satisfaction_meter = db.Column(db.Integer, nullable=False, default=80)
    comments = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    complaint = db.relationship("Complaint", back_populates="feedback")


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.complaint_id", ondelete="CASCADE"), nullable=True
    )
    message = db.Column(db.String(300), nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    user = db.relationship("User", back_populates="notifications")
    complaint = db.relationship("Complaint", lazy=True)


class ComplaintHistory(db.Model):
    __tablename__ = "complaint_history"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.complaint_id", ondelete="CASCADE"), nullable=False
    )
    changed_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    old_status = db.Column(db.String(20))
    new_status = db.Column(db.String(20), nullable=False)
    changed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    note = db.Column(db.String(400))

    complaint = db.relationship("Complaint", back_populates="history_entries")
    actor = db.relationship("User", lazy=True)


class EscalationLog(db.Model):
    __tablename__ = "escalation_log"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer, db.ForeignKey("complaints.complaint_id", ondelete="CASCADE"), nullable=False
    )
    escalated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    reason = db.Column(db.String(300), nullable=False)
    escalated_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    sla_breach_hours = db.Column(db.Numeric(8, 2), nullable=False, default=0)

    complaint = db.relationship("Complaint", back_populates="escalations")
    actor = db.relationship("User", lazy=True)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"))
    action = db.Column(db.String(100), nullable=False)
    entity_name = db.Column(db.String(50), nullable=False)
    entity_id = db.Column(db.Integer)
    extra_data = db.Column("metadata", JSON)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    actor = db.relationship("User", lazy=True)
