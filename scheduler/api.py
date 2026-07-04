from __future__ import annotations

import json
import mimetypes
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .auth import create_token, parse_token
from .config import BASE_DIR
from .db import connect, migrate
from .service import (
    AppError,
    create_batch,
    create_job,
    create_project,
    create_queue,
    get_job_detail,
    list_jobs,
    list_projects,
    list_queues,
    list_retry_policies,
    login,
    metrics,
    register,
    retry_dead_job,
    set_queue_paused,
)


PUBLIC = {"/api/health", "/api/auth/register", "/api/auth/login"}
WEB_DIR = BASE_DIR / "web"


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "DistributedScheduler/1.0"

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if not path.startswith("/api/"):
                self._serve_static(path)
                return
            principal = None
            if path not in PUBLIC:
                principal = self._principal()
            data = self._read_json()
            query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
            conn = connect()
            try:
                result = self._route(conn, method, path, data, query, principal)
            finally:
                conn.close()
            self._json(200, result)
        except AppError as exc:
            self._json(exc.status, {"error": {"code": exc.code, "message": exc.message}})
        except ValueError as exc:
            self._json(401, {"error": {"code": "unauthorized", "message": str(exc)}})
        except Exception as exc:
            self._json(500, {"error": {"code": "internal_error", "message": str(exc)}})

    def _route(self, conn, method, path, data, query, principal):
        if method == "GET" and path == "/api/health":
            return {"ok": True}
        if method == "POST" and path == "/api/auth/register":
            user = register(conn, data.get("email", ""), data.get("password", ""), data.get("organization", "Default Org"))
            return {"token": create_token(user), "user": user}
        if method == "POST" and path == "/api/auth/login":
            user = login(conn, data.get("email", ""), data.get("password", ""))
            return {"token": create_token(user), "user": user}
        if method == "GET" and path == "/api/projects":
            return {"items": list_projects(conn, principal.org_id)}
        if method == "POST" and path == "/api/projects":
            return create_project(conn, principal.org_id, data.get("name", ""), data.get("description", ""))
        if method == "GET" and path == "/api/retry-policies":
            return {"items": list_retry_policies(conn)}
        if method == "GET" and path == "/api/queues":
            return {"items": list_queues(conn, principal.org_id)}
        if method == "POST" and path == "/api/queues":
            return create_queue(conn, principal.org_id, data)
        if method == "POST" and path.startswith("/api/queues/") and path.endswith("/pause"):
            return set_queue_paused(conn, principal.org_id, int(path.split("/")[3]), True)
        if method == "POST" and path.startswith("/api/queues/") and path.endswith("/resume"):
            return set_queue_paused(conn, principal.org_id, int(path.split("/")[3]), False)
        if method == "GET" and path == "/api/jobs":
            return list_jobs(conn, principal.org_id, query)
        if method == "POST" and path == "/api/jobs":
            return create_job(conn, principal.org_id, data)
        if method == "POST" and path == "/api/jobs/batch":
            return create_batch(conn, principal.org_id, data)
        if method == "GET" and path.startswith("/api/jobs/"):
            return get_job_detail(conn, principal.org_id, int(path.split("/")[3]))
        if method == "POST" and path.startswith("/api/jobs/") and path.endswith("/retry"):
            return retry_dead_job(conn, principal.org_id, int(path.split("/")[3]))
        if method == "GET" and path == "/api/metrics":
            return metrics(conn, principal.org_id)
        raise AppError(404, "endpoint not found", "not_found")

    def _principal(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise ValueError("missing bearer token")
        return parse_token(auth.removeprefix("Bearer ").strip())

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _json(self, status: int, data: dict) -> None:
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        target = (WEB_DIR / path.lstrip("/")).resolve()
        if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
            self.send_error(403)
            return
        if not target.exists() or target.is_dir():
            self.send_error(404)
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(target))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print("%s - %s" % (self.address_string(), fmt % args))


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run Distributed Job Scheduler API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    migrate()
    server = ThreadingHTTPServer((args.host, args.port), ApiHandler)
    print(f"API and dashboard running at http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
