# AtomQuest Goal & Performance Portal

Web-based portal for goal creation, manager approval, and quarterly check-ins.

## Features
- Employee goal creation with weightage validation (min 10%, max 8 goals, total 100%).
- Manager approval workflow with inline edits and returns.
- Shared goals pushed to multiple employees with synced achievement updates.
- Quarterly check-ins with computed progress scores.
- Admin dashboard for completion tracking, audit logs, and CSV export.

## Quick start
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Visit `http://localhost:5000`.

## Demo logins
- Admin: `admin@example.com / admin123`
- Manager: `manager@example.com / manager123`
- Manager 2: `manager2@example.com / manager123`
- Employee: `employee@example.com / employee123`
- More employees: `employee2-5@example.com / employee123`

## Notes
- Check-in windows follow the BRD schedule (May, July, October, January, March/April).
- Update `SUBMISSION.md` with your live URL and repository link before submission.
- Architecture diagram lives at `docs/architecture.svg`.
