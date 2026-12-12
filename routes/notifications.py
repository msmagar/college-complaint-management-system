from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from extensions import db
from models import Notification
from routes.common import normalize_text

notifications_bp = Blueprint("notifications", __name__)


@notifications_bp.route("/notifications")
@login_required
def notifications_page():
    mode = normalize_text(request.args.get("mode")).lower()
    query = Notification.query.filter_by(user_id=current_user.user_id)
    if mode == "unread":
        query = query.filter_by(is_read=False)
    notifications = query.order_by(Notification.created_at.desc()).all()
    unread_count = Notification.query.filter_by(user_id=current_user.user_id, is_read=False).count()

    return render_template(
        "dashboard/notifications.html",
        page_title="Notifications",
        breadcrumbs=[("Dashboard", "/dashboard"), ("Notifications", None)],
        notifications=notifications,
        mode=mode,
        unread_count=unread_count,
    )


@notifications_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notification_id):
    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=current_user.user_id,
    ).first_or_404()
    notification.is_read = True
    db.session.commit()
    return redirect(request.referrer or url_for("notifications.notifications_page"))


@notifications_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    Notification.query.filter_by(user_id=current_user.user_id, is_read=False).update(
        {"is_read": True},
        synchronize_session=False,
    )
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.notifications_page"))
