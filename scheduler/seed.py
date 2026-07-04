from __future__ import annotations

from .db import connect, migrate
from .service import create_job, create_project, create_queue, register


def main() -> None:
    migrate()
    conn = connect()
    try:
        try:
            user = register(conn, "admin@example.com", "password123", "Demo Org")
        except Exception:
            user = dict(conn.execute("SELECT id, org_id, email, role FROM users WHERE email='admin@example.com'").fetchone())
        project = conn.execute("SELECT * FROM projects WHERE org_id=? AND name='Demo Project'", (user["org_id"],)).fetchone()
        if not project:
            project = create_project(conn, user["org_id"], "Demo Project", "Seed project for dashboard demo")
        queue = conn.execute("SELECT * FROM queues WHERE project_id=? AND name='default'", (project["id"],)).fetchone()
        if not queue:
            queue = create_queue(conn, user["org_id"], {"project_id": project["id"], "name": "default", "concurrency_limit": 2})
        create_job(conn, user["org_id"], {"queue_id": queue["id"], "type": "echo", "payload": {"message": "hello"}})
        create_job(conn, user["org_id"], {"queue_id": queue["id"], "type": "fail_n_times", "payload": {"fail_until_attempt": 1}})
    finally:
        conn.close()
    print("Seeded admin@example.com / password123")


if __name__ == "__main__":
    main()
