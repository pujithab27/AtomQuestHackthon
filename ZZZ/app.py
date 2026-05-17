import csv
import json
import os
import uuid
from datetime import date, datetime
from functools import wraps
from io import BytesIO, StringIO

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from models import AuditLog, Goal, GoalProgress, GoalSheet, ManagerCheckin, User, db


THRUST_AREAS = [
    "Growth",
    "Customer Success",
    "Operational Excellence",
    "People & Culture",
    "Innovation",
    "Quality",
]

UOM_TYPES = [
    ("numeric", "Numeric"),
    ("percent", "Percent"),
    ("timeline", "Timeline"),
    ("zero", "Zero-based"),
]

UOM_DIRECTIONS = [
    ("min", "Higher is better"),
    ("max", "Lower is better"),
]

QUARTERS = ["Q1", "Q2", "Q3", "Q4"]


def create_app():
    app = Flask(__name__, template_folder="app/templates", static_folder="app/static")
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///goal_portal.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", "dev-secret")
    db.init_app(app)

    with app.app_context():
        db.create_all()
        seed_data()

    @app.context_processor
    def inject_globals():
        user = get_current_user()
        return {"current_user": user, "QUARTERS": QUARTERS}

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            return view(*args, **kwargs)

        return wrapped

    def role_required(*roles):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                user = get_current_user()
                if not user or user.role not in roles:
                    flash("You do not have access to that page.", "error")
                    return redirect(url_for("dashboard"))
                return view(*args, **kwargs)

            return wrapped

        return decorator

    def get_current_user():
        user_id = session.get("user_id")
        if not user_id:
            return None
        return User.query.get(user_id)

    def current_cycle_year():
        return date.today().year

    def get_active_window():
        month = date.today().month
        if month == 5:
            return "goal_setting"
        if month == 7:
            return "Q1"
        if month == 10:
            return "Q2"
        if month == 1:
            return "Q3"
        if month in (3, 4):
            return "Q4"
        return None

    def is_goal_setting_open():
        return get_active_window() == "goal_setting"

    def can_edit_goals(sheet):
        if sheet.status not in ("draft", "unlocked"):
            return False
        return is_goal_setting_open() or sheet.status == "unlocked"

    def get_or_create_sheet(employee_id):
        cycle_year = current_cycle_year()
        sheet = GoalSheet.query.filter_by(employee_id=employee_id, cycle_year=cycle_year).first()
        if not sheet:
            sheet = GoalSheet(employee_id=employee_id, cycle_year=cycle_year, status="draft")
            db.session.add(sheet)
            db.session.commit()
        return sheet

    def parse_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def compute_progress(goal, progress):
        if not progress or not progress.actual_achievement:
            return None
        if goal.uom_type in ("numeric", "percent"):
            target = parse_float(goal.target_value)
            actual = parse_float(progress.actual_achievement)
            if not target or actual is None:
                return None
            if goal.uom_direction == "max":
                if actual == 0:
                    return None
                return target / actual
            return actual / target
        if goal.uom_type == "timeline":
            try:
                target_date = date.fromisoformat(goal.target_value)
                actual_date = date.fromisoformat(progress.actual_achievement)
            except ValueError:
                return None
            return 1.0 if actual_date <= target_date else 0.0
        if goal.uom_type == "zero":
            actual = parse_float(progress.actual_achievement)
            if actual is None:
                return None
            return 1.0 if actual == 0 else 0.0
        return None

    def weightage_summary(goals):
        total = sum(goal.weightage for goal in goals)
        return total

    def validate_goal_sheet(goals):
        if len(goals) > 8:
            return False, "You can have at most 8 goals."
        if any(goal.weightage < 10 for goal in goals):
            return False, "Each goal must have a minimum weightage of 10%."
        total = weightage_summary(goals)
        if total != 100:
            return False, f"Total weightage must be 100%. Current total is {total}%."
        return True, ""

    def log_goal_change(goal, user, changes):
        if not changes:
            return
        summary = json.dumps(changes, indent=2)
        audit = AuditLog(goal_id=goal.id, changed_by_id=user.id, change_summary=summary)
        db.session.add(audit)

    def shared_goals_for_group(group_id):
        return Goal.query.filter_by(shared_group_id=group_id).all()

    def update_shared_progress(group_id, quarter, actual_value, status):
        goals = shared_goals_for_group(group_id)
        for goal in goals:
            progress = GoalProgress.query.filter_by(goal_id=goal.id, quarter=quarter).first()
            if not progress:
                progress = GoalProgress(goal_id=goal.id, quarter=quarter)
                db.session.add(progress)
            progress.actual_achievement = actual_value
            progress.status = status

    @app.route("/")
    def index():
        if session.get("user_id"):
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            user = User.query.filter_by(email=email).first()
            if user and check_password_hash(user.password_hash, password):
                session["user_id"] = user.id
                flash("Welcome back!", "success")
                return redirect(url_for("dashboard"))
            flash("Invalid credentials.", "error")
        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        user = get_current_user()
        return render_template(
            "dashboard.html",
            role=user.role,
            active_window=get_active_window(),
        )

    @app.route("/goals")
    @login_required
    @role_required("employee")
    def goals():
        user = get_current_user()
        sheet = get_or_create_sheet(user.id)
        goals_list = Goal.query.filter_by(sheet_id=sheet.id).order_by(Goal.created_at).all()
        total_weightage = weightage_summary(goals_list)
        return render_template(
            "employee_goals.html",
            sheet=sheet,
            goals=goals_list,
            total_weightage=total_weightage,
            can_edit=can_edit_goals(sheet),
            goal_setting_open=is_goal_setting_open(),
        )

    @app.route("/goals/new", methods=["GET", "POST"])
    @login_required
    @role_required("employee")
    def goal_new():
        user = get_current_user()
        sheet = get_or_create_sheet(user.id)
        if not can_edit_goals(sheet):
            flash("Goal setting is closed or your sheet is locked.", "error")
            return redirect(url_for("goals"))
        existing_count = Goal.query.filter_by(sheet_id=sheet.id).count()
        if existing_count >= 8:
            flash("You already have 8 goals.", "error")
            return redirect(url_for("goals"))
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            thrust_area = request.form.get("thrust_area", "").strip()
            uom_type = request.form.get("uom_type", "")
            uom_direction = request.form.get("uom_direction") or None
            target_value = request.form.get("target_value", "").strip()
            weightage = parse_float(request.form.get("weightage", ""))
            if not title or not description or not target_value:
                flash("All fields are required.", "error")
                return redirect(url_for("goal_new"))
            if uom_type in ("numeric", "percent") and not uom_direction:
                flash("Select a direction for numeric or percent goals.", "error")
                return redirect(url_for("goal_new"))
            if weightage is None or weightage < 10:
                flash("Weightage must be at least 10%.", "error")
                return redirect(url_for("goal_new"))
            goal = Goal(
                sheet_id=sheet.id,
                title=title,
                description=description,
                thrust_area=thrust_area,
                uom_type=uom_type,
                uom_direction=uom_direction,
                target_value=target_value,
                weightage=int(weightage),
            )
            db.session.add(goal)
            db.session.commit()
            flash("Goal added.", "success")
            return redirect(url_for("goals"))
        return render_template(
            "goal_form.html",
            thrust_areas=THRUST_AREAS,
            uom_types=UOM_TYPES,
            uom_directions=UOM_DIRECTIONS,
            goal=None,
            is_shared=False,
            is_primary=True,
        )

    @app.route("/goals/<int:goal_id>/edit", methods=["GET", "POST"])
    @login_required
    def goal_edit(goal_id):
        user = get_current_user()
        goal = Goal.query.get_or_404(goal_id)
        sheet = goal.sheet
        if user.role == "employee":
            if sheet.employee_id != user.id:
                flash("You do not have access to this goal.", "error")
                return redirect(url_for("goals"))
            if not can_edit_goals(sheet):
                flash("Goal sheet is locked or goal setting is closed.", "error")
                return redirect(url_for("goals"))
        elif user.role == "manager":
            if goal.sheet.employee.manager_id != user.id:
                flash("You do not have access to this goal.", "error")
                return redirect(url_for("dashboard"))
        elif user.role != "admin":
            flash("You do not have access to this goal.", "error")
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            changes = {}
            if goal.is_shared and not goal.is_primary and user.role == "employee":
                weightage = parse_float(request.form.get("weightage", ""))
                if weightage is None or weightage < 10:
                    flash("Weightage must be at least 10%.", "error")
                    return redirect(url_for("goal_edit", goal_id=goal.id))
                if weightage != goal.weightage:
                    changes["weightage"] = {"old": goal.weightage, "new": int(weightage)}
                    goal.weightage = int(weightage)
            else:
                fields = {
                    "title": request.form.get("title", "").strip(),
                    "description": request.form.get("description", "").strip(),
                    "thrust_area": request.form.get("thrust_area", "").strip(),
                    "uom_type": request.form.get("uom_type", ""),
                    "uom_direction": request.form.get("uom_direction") or None,
                    "target_value": request.form.get("target_value", "").strip(),
                    "weightage": parse_float(request.form.get("weightage", "")),
                }
                if not fields["title"] or not fields["description"] or not fields["target_value"]:
                    flash("All fields are required.", "error")
                    return redirect(url_for("goal_edit", goal_id=goal.id))
                if fields["uom_type"] in ("numeric", "percent") and not fields["uom_direction"]:
                    flash("Select a direction for numeric or percent goals.", "error")
                    return redirect(url_for("goal_edit", goal_id=goal.id))
                if fields["weightage"] is None or fields["weightage"] < 10:
                    flash("Weightage must be at least 10%.", "error")
                    return redirect(url_for("goal_edit", goal_id=goal.id))
                for key, value in fields.items():
                    current_value = getattr(goal, key)
                    normalized_value = int(value) if key == "weightage" else value
                    if normalized_value != current_value:
                        changes[key] = {"old": current_value, "new": normalized_value}
                        setattr(goal, key, normalized_value)
                if goal.is_shared and goal.is_primary and goal.shared_group_id:
                    shared_fields = [
                        "title",
                        "description",
                        "thrust_area",
                        "uom_type",
                        "uom_direction",
                        "target_value",
                    ]
                    if any(field in changes for field in shared_fields):
                        for shared_goal in shared_goals_for_group(goal.shared_group_id):
                            if shared_goal.id != goal.id:
                                for field in shared_fields:
                                    setattr(shared_goal, field, getattr(goal, field))
            if sheet.approved_at:
                log_goal_change(goal, user, changes)
            db.session.commit()
            flash("Goal updated.", "success")
            if user.role == "employee":
                return redirect(url_for("goals"))
            return redirect(url_for("dashboard"))
        return render_template(
            "goal_form.html",
            thrust_areas=THRUST_AREAS,
            uom_types=UOM_TYPES,
            uom_directions=UOM_DIRECTIONS,
            goal=goal,
            is_shared=goal.is_shared,
            is_primary=goal.is_primary,
        )

    @app.route("/goals/<int:goal_id>/delete", methods=["POST"])
    @login_required
    @role_required("employee")
    def goal_delete(goal_id):
        user = get_current_user()
        goal = Goal.query.get_or_404(goal_id)
        sheet = goal.sheet
        if sheet.employee_id != user.id:
            flash("You do not have access to this goal.", "error")
            return redirect(url_for("goals"))
        if not can_edit_goals(sheet):
            flash("Goal sheet is locked or goal setting is closed.", "error")
            return redirect(url_for("goals"))
        if goal.is_shared:
            flash("Shared goals can only be managed by the owner.", "error")
            return redirect(url_for("goals"))
        db.session.delete(goal)
        db.session.commit()
        flash("Goal removed.", "success")
        return redirect(url_for("goals"))

    @app.route("/goals/submit", methods=["POST"])
    @login_required
    @role_required("employee")
    def goal_submit():
        user = get_current_user()
        sheet = get_or_create_sheet(user.id)
        if not can_edit_goals(sheet):
            flash("Goal setting is closed or your sheet is locked.", "error")
            return redirect(url_for("goals"))
        goals_list = Goal.query.filter_by(sheet_id=sheet.id).all()
        valid, message = validate_goal_sheet(goals_list)
        if not valid:
            flash(message, "error")
            return redirect(url_for("goals"))
        sheet.status = "submitted"
        sheet.submitted_at = datetime.utcnow()
        db.session.commit()
        flash("Goals submitted for approval.", "success")
        return redirect(url_for("goals"))

    @app.route("/checkins", methods=["GET", "POST"])
    @login_required
    @role_required("employee")
    def employee_checkins():
        user = get_current_user()
        sheet = get_or_create_sheet(user.id)
        goals_list = Goal.query.filter_by(sheet_id=sheet.id).all()
        active_quarter = get_active_window()
        can_checkin = sheet.status in ("approved", "unlocked")
        if request.method == "POST":
            if not can_checkin:
                flash("Your goals must be approved before check-ins.", "error")
                return redirect(url_for("employee_checkins"))
            if active_quarter not in QUARTERS:
                flash("Check-ins are not open right now.", "error")
                return redirect(url_for("employee_checkins"))
            for goal in goals_list:
                if goal.is_shared and not goal.is_primary:
                    continue
                actual_value = request.form.get(f"actual_{goal.id}", "").strip()
                status = request.form.get(f"status_{goal.id}", "").strip()
                if not actual_value:
                    continue
                if goal.is_shared and goal.shared_group_id:
                    update_shared_progress(goal.shared_group_id, active_quarter, actual_value, status)
                else:
                    progress = GoalProgress.query.filter_by(
                        goal_id=goal.id, quarter=active_quarter
                    ).first()
                    if not progress:
                        progress = GoalProgress(goal_id=goal.id, quarter=active_quarter)
                        db.session.add(progress)
                    progress.actual_achievement = actual_value
                    progress.status = status
            db.session.commit()
            flash("Check-in saved.", "success")
            return redirect(url_for("employee_checkins"))

        progress_map = {
            (p.goal_id, p.quarter): p
            for p in GoalProgress.query.filter_by(quarter=active_quarter).all()
        }
        progress_scores = {}
        for goal in goals_list:
            progress = progress_map.get((goal.id, active_quarter))
            progress_scores[goal.id] = compute_progress(goal, progress)
        return render_template(
            "checkins.html",
            goals=goals_list,
            active_quarter=active_quarter,
            progress_map=progress_map,
            progress_scores=progress_scores,
            can_submit=active_quarter in QUARTERS and can_checkin,
            needs_approval=not can_checkin,
        )

    @app.route("/manager/approvals")
    @login_required
    @role_required("manager")
    def manager_approvals():
        user = get_current_user()
        team_ids = [report.id for report in user.direct_reports]
        sheets = (
            GoalSheet.query.filter(GoalSheet.employee_id.in_(team_ids))
            .filter(GoalSheet.status == "submitted")
            .all()
        )
        return render_template("manager_approvals.html", sheets=sheets)

    @app.route("/manager/approvals/<int:sheet_id>", methods=["GET", "POST"])
    @login_required
    @role_required("manager")
    def manager_approval_detail(sheet_id):
        user = get_current_user()
        sheet = GoalSheet.query.get_or_404(sheet_id)
        if sheet.employee.manager_id != user.id:
            flash("You do not manage this employee.", "error")
            return redirect(url_for("manager_approvals"))
        goals_list = Goal.query.filter_by(sheet_id=sheet.id).all()
        if request.method == "POST":
            action = request.form.get("action")
            changes_detected = False
            for goal in goals_list:
                weightage = parse_float(request.form.get(f"weightage_{goal.id}", goal.weightage))
                if weightage is None or weightage < 10:
                    flash("Weightage must be at least 10%.", "error")
                    return redirect(url_for("manager_approval_detail", sheet_id=sheet.id))
                if int(weightage) != goal.weightage:
                    goal.weightage = int(weightage)
                    changes_detected = True
                if not goal.is_shared:
                    target_value = request.form.get(f"target_{goal.id}", goal.target_value).strip()
                    if target_value and target_value != goal.target_value:
                        goal.target_value = target_value
                        changes_detected = True
                elif goal.is_primary:
                    target_value = request.form.get(f"target_{goal.id}", goal.target_value).strip()
                    if target_value and target_value != goal.target_value:
                        for shared_goal in shared_goals_for_group(goal.shared_group_id):
                            shared_goal.target_value = target_value
                        changes_detected = True
            if action == "return":
                sheet.status = "draft"
                db.session.commit()
                flash("Sheet returned for rework.", "success")
                return redirect(url_for("manager_approvals"))
            valid, message = validate_goal_sheet(goals_list)
            if not valid:
                flash(message, "error")
                return redirect(url_for("manager_approval_detail", sheet_id=sheet.id))
            sheet.status = "approved"
            sheet.approved_at = datetime.utcnow()
            if changes_detected:
                flash("Updates saved and sheet approved.", "success")
            else:
                flash("Sheet approved.", "success")
            db.session.commit()
            return redirect(url_for("manager_approvals"))
        return render_template("manager_approval_detail.html", sheet=sheet, goals=goals_list)

    @app.route("/manager/checkins", methods=["GET", "POST"])
    @login_required
    @role_required("manager")
    def manager_checkins():
        user = get_current_user()
        active_quarter = get_active_window()
        team = user.direct_reports
        if request.method == "POST":
            if active_quarter not in QUARTERS:
                flash("Check-ins are not open right now.", "error")
                return redirect(url_for("manager_checkins"))
            employee_id = int(request.form.get("employee_id"))
            comment = request.form.get("comment", "").strip()
            if not comment:
                flash("Comment is required.", "error")
                return redirect(url_for("manager_checkins"))
            checkin = ManagerCheckin(
                employee_id=employee_id,
                quarter=active_quarter,
                manager_id=user.id,
                comment=comment,
            )
            db.session.add(checkin)
            db.session.commit()
            flash("Check-in comment saved.", "success")
            return redirect(url_for("manager_checkins"))

        progress = GoalProgress.query.filter_by(quarter=active_quarter).all()
        progress_map = {(p.goal_id, p.quarter): p for p in progress}
        checkin_map = {
            (c.employee_id, c.quarter): c
            for c in ManagerCheckin.query.filter_by(quarter=active_quarter).all()
        }
        team_data = []
        for employee in team:
            sheet = get_or_create_sheet(employee.id)
            goals_list = Goal.query.filter_by(sheet_id=sheet.id).all()
            team_data.append(
                {
                    "employee": employee,
                    "goals": goals_list,
                }
            )
        return render_template(
            "manager_checkins.html",
            team_data=team_data,
            progress_map=progress_map,
            checkin_map=checkin_map,
            active_quarter=active_quarter,
            can_submit=active_quarter in QUARTERS,
        )

    @app.route("/shared-goals", methods=["GET", "POST"])
    @login_required
    @role_required("manager", "admin")
    def shared_goals():
        user = get_current_user()
        employees = User.query.filter_by(role="employee").all()
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            thrust_area = request.form.get("thrust_area", "").strip()
            uom_type = request.form.get("uom_type", "")
            uom_direction = request.form.get("uom_direction") or None
            target_value = request.form.get("target_value", "").strip()
            primary_owner_id = int(request.form.get("primary_owner_id"))
            recipient_ids = request.form.getlist("recipient_ids")
            weightage = parse_float(request.form.get("weightage", ""))
            if not title or not description or not target_value:
                flash("All fields are required.", "error")
                return redirect(url_for("shared_goals"))
            if uom_type in ("numeric", "percent") and not uom_direction:
                flash("Select a direction for numeric or percent goals.", "error")
                return redirect(url_for("shared_goals"))
            if weightage is None or weightage < 10:
                flash("Weightage must be at least 10%.", "error")
                return redirect(url_for("shared_goals"))
            group_id = uuid.uuid4().hex
            owner = User.query.get(primary_owner_id)
            if not owner:
                flash("Primary owner not found.", "error")
                return redirect(url_for("shared_goals"))
            sheet = get_or_create_sheet(owner.id)
            if len(sheet.goals) >= 8:
                flash(f"{owner.name} already has 8 goals.", "error")
                return redirect(url_for("shared_goals"))
            shared_goal = Goal(
                sheet_id=sheet.id,
                title=title,
                description=description,
                thrust_area=thrust_area,
                uom_type=uom_type,
                uom_direction=uom_direction,
                target_value=target_value,
                weightage=int(weightage),
                is_shared=True,
                is_primary=True,
                shared_group_id=group_id,
                shared_primary_user_id=owner.id,
            )
            db.session.add(shared_goal)
            for recipient_id in recipient_ids:
                recipient_id_int = int(recipient_id)
                if recipient_id_int == owner.id:
                    continue
                recipient = User.query.get(recipient_id_int)
                if not recipient:
                    continue
                recipient_sheet = get_or_create_sheet(recipient.id)
                if len(recipient_sheet.goals) >= 8:
                    continue
                link_goal = Goal(
                    sheet_id=recipient_sheet.id,
                    title=title,
                    description=description,
                    thrust_area=thrust_area,
                    uom_type=uom_type,
                    uom_direction=uom_direction,
                    target_value=target_value,
                    weightage=int(weightage),
                    is_shared=True,
                    is_primary=False,
                    shared_group_id=group_id,
                    shared_primary_user_id=owner.id,
                )
                db.session.add(link_goal)
            db.session.commit()
            flash("Shared goal created.", "success")
            return redirect(url_for("shared_goals"))
        shared_goal_groups = (
            Goal.query.filter_by(is_shared=True, is_primary=True)
            .order_by(Goal.created_at.desc())
            .all()
        )
        return render_template(
            "shared_goal_form.html",
            employees=employees,
            thrust_areas=THRUST_AREAS,
            uom_types=UOM_TYPES,
            uom_directions=UOM_DIRECTIONS,
            shared_goal_groups=shared_goal_groups,
        )

    @app.route("/admin/unlock", methods=["GET", "POST"])
    @login_required
    @role_required("admin")
    def admin_unlock():
        if request.method == "POST":
            sheet_id = int(request.form.get("sheet_id"))
            action = request.form.get("action")
            sheet = GoalSheet.query.get_or_404(sheet_id)
            if action == "unlock":
                sheet.status = "unlocked"
            elif action == "lock":
                sheet.status = "approved"
            db.session.commit()
            flash("Sheet status updated.", "success")
            return redirect(url_for("admin_unlock"))
        sheets = GoalSheet.query.filter(GoalSheet.status.in_(["approved", "unlocked"])).all()
        return render_template("admin_unlock.html", sheets=sheets)

    @app.route("/admin/audit")
    @login_required
    @role_required("admin")
    def admin_audit():
        logs = AuditLog.query.order_by(AuditLog.changed_at.desc()).limit(200).all()
        return render_template("audit_logs.html", logs=logs)

    @app.route("/admin/completion")
    @login_required
    @role_required("admin")
    def admin_completion():
        employees = User.query.filter_by(role="employee").all()
        completion_data = []
        for employee in employees:
            sheet = get_or_create_sheet(employee.id)
            for quarter in QUARTERS:
                goals_list = Goal.query.filter_by(sheet_id=sheet.id).all()
                goal_ids = [goal.id for goal in goals_list]
                progress_count = (
                    GoalProgress.query.filter(GoalProgress.goal_id.in_(goal_ids))
                    .filter_by(quarter=quarter)
                    .count()
                )
                employee_done = goal_ids and progress_count == len(goal_ids)
                manager_checkin = ManagerCheckin.query.filter_by(
                    employee_id=employee.id, quarter=quarter
                ).first()
                completion_data.append(
                    {
                        "employee": employee,
                        "quarter": quarter,
                        "employee_done": employee_done,
                        "manager_done": bool(manager_checkin),
                    }
                )
        return render_template("completion_dashboard.html", completion_data=completion_data)

    @app.route("/admin/employees")
    @login_required
    @role_required("admin")
    def admin_employees():
        users = User.query.order_by(User.role.desc(), User.name.asc()).all()
        directory = []
        for user in users:
            manager_name = user.manager.name if user.manager else "-"
            sheet_status = "-"
            goal_count = "-"
            if user.role == "employee":
                sheet = GoalSheet.query.filter_by(
                    employee_id=user.id, cycle_year=current_cycle_year()
                ).first()
                if sheet:
                    sheet_status = sheet.status
                    goal_count = len(sheet.goals)
                else:
                    sheet_status = "not started"
                    goal_count = 0
            directory.append(
                {
                    "user": user,
                    "manager_name": manager_name,
                    "sheet_status": sheet_status,
                    "goal_count": goal_count,
                }
            )
        return render_template("admin_employees.html", directory=directory)

    @app.route("/admin/report.csv")
    @login_required
    @role_required("admin")
    def admin_report():
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Employee",
                "Goal",
                "Thrust Area",
                "Target",
                "Quarter",
                "Achievement",
                "Status",
                "Progress Score",
            ]
        )
        goals = Goal.query.all()
        for goal in goals:
            latest_progress = (
                GoalProgress.query.filter_by(goal_id=goal.id)
                .order_by(GoalProgress.updated_at.desc())
                .first()
            )
            progress_score = compute_progress(goal, latest_progress)
            writer.writerow(
                [
                    goal.sheet.employee.name,
                    goal.title,
                    goal.thrust_area,
                    goal.target_value,
                    latest_progress.quarter if latest_progress else "",
                    latest_progress.actual_achievement if latest_progress else "",
                    latest_progress.status if latest_progress else "",
                    f"{progress_score:.2f}" if progress_score is not None else "",
                ]
            )
        data = output.getvalue().encode("utf-8")
        return send_file(
            BytesIO(data),
            mimetype="text/csv",
            as_attachment=True,
            download_name="achievement_report.csv",
        )

    return app


def seed_data():
    if User.query.first():
        return
    def hash_password(raw_password):
        return generate_password_hash(raw_password, method="pbkdf2:sha256")

    admin = User(
        name="Admin User",
        email="admin@example.com",
        role="admin",
        password_hash=hash_password("admin123"),
    )
    manager = User(
        name="Manager One",
        email="manager@example.com",
        role="manager",
        password_hash=hash_password("manager123"),
    )
    manager_two = User(
        name="Manager Two",
        email="manager2@example.com",
        role="manager",
        password_hash=hash_password("manager123"),
    )
    employee = User(
        name="Employee One",
        email="employee@example.com",
        role="employee",
        password_hash=hash_password("employee123"),
        manager=manager,
    )
    employee_two = User(
        name="Employee Two",
        email="employee2@example.com",
        role="employee",
        password_hash=hash_password("employee123"),
        manager=manager,
    )
    employee_three = User(
        name="Employee Three",
        email="employee3@example.com",
        role="employee",
        password_hash=hash_password("employee123"),
        manager=manager,
    )
    employee_four = User(
        name="Employee Four",
        email="employee4@example.com",
        role="employee",
        password_hash=hash_password("employee123"),
        manager=manager_two,
    )
    employee_five = User(
        name="Employee Five",
        email="employee5@example.com",
        role="employee",
        password_hash=hash_password("employee123"),
        manager=manager_two,
    )
    db.session.add_all(
        [
            admin,
            manager,
            manager_two,
            employee,
            employee_two,
            employee_three,
            employee_four,
            employee_five,
        ]
    )
    db.session.commit()


if __name__ == "__main__":
    app = create_app()
    app.run(debug=True)
