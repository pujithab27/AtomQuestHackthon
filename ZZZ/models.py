from datetime import datetime

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    role = db.Column(db.String(30), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    manager_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    manager = db.relationship("User", remote_side=[id], backref="direct_reports")


class GoalSheet(db.Model):
    __tablename__ = "goal_sheets"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    cycle_year = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="draft")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    submitted_at = db.Column(db.DateTime, nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship("User", backref="goal_sheets")


class Goal(db.Model):
    __tablename__ = "goals"

    id = db.Column(db.Integer, primary_key=True)
    sheet_id = db.Column(db.Integer, db.ForeignKey("goal_sheets.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    thrust_area = db.Column(db.String(120), nullable=False)
    uom_type = db.Column(db.String(30), nullable=False)
    uom_direction = db.Column(db.String(30), nullable=True)
    target_value = db.Column(db.String(120), nullable=False)
    weightage = db.Column(db.Integer, nullable=False)
    is_shared = db.Column(db.Boolean, default=False, nullable=False)
    is_primary = db.Column(db.Boolean, default=False, nullable=False)
    shared_group_id = db.Column(db.String(60), nullable=True)
    shared_primary_user_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    sheet = db.relationship("GoalSheet", backref="goals")


class GoalProgress(db.Model):
    __tablename__ = "goal_progress"

    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey("goals.id"), nullable=False)
    quarter = db.Column(db.String(10), nullable=False)
    actual_achievement = db.Column(db.String(120), nullable=True)
    status = db.Column(db.String(30), nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    goal = db.relationship("Goal", backref="progress_updates")


class ManagerCheckin(db.Model):
    __tablename__ = "manager_checkins"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    quarter = db.Column(db.String(10), nullable=False)
    manager_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    comment = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    employee = db.relationship("User", foreign_keys=[employee_id])
    manager = db.relationship("User", foreign_keys=[manager_id])


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(db.Integer, db.ForeignKey("goals.id"), nullable=False)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    change_summary = db.Column(db.Text, nullable=False)
    changed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    goal = db.relationship("Goal", backref="audit_logs")
    changed_by = db.relationship("User")
