from __future__ import annotations

import math
import os
import random
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash


BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "instance" / "monitoring.db"
DEFAULT_ADMIN_PASSWORD_HASH = "scrypt:32768:8:1$T5suNEURKcqZVIxf$cb38a069a7ddc80208f1f4b2c570c79e637c5c5be4a7d010ee6241112e1fb83d45840ea63ae3d818a89b1f96cef6edb3817aec6f0a0a04a8c675ed8195ed9968"


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-this-key"),
        DATABASE=str(DATABASE),
        SIMULATION_INTERVAL=10,
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME", "admin"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        ADMIN_PASSWORD_HASH=os.environ.get("ADMIN_PASSWORD_HASH", DEFAULT_ADMIN_PASSWORD_HASH),
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    register_routes(app)

    with app.app_context():
        init_db()

    return app


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def add_column_if_missing(db: sqlite3.Connection, table: str, name: str, definition: str) -> None:
    columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if name not in columns:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def init_db() -> None:
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            location TEXT NOT NULL,
            connected INTEGER NOT NULL DEFAULT 1,
            base_temperature REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL REFERENCES cameras(id) ON DELETE CASCADE,
            current_temperature REAL NOT NULL,
            max_temperature REAL NOT NULL,
            average_temperature REAL NOT NULL,
            status TEXT NOT NULL,
            captured_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL REFERENCES cameras(id) ON DELETE CASCADE,
            level TEXT NOT NULL,
            max_temperature REAL NOT NULL,
            message TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0,
            acknowledged_by INTEGER REFERENCES users(id),
            acknowledged_at TEXT
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    add_column_if_missing(db, "readings", "min_temperature", "REAL NOT NULL DEFAULT 0")
    add_column_if_missing(db, "readings", "p95_temperature", "REAL NOT NULL DEFAULT 0")
    add_column_if_missing(db, "alerts", "p95_temperature", "REAL NOT NULL DEFAULT 0")
    add_column_if_missing(db, "alerts", "telegram_sent", "INTEGER NOT NULL DEFAULT 0")

    db.executemany(
        "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
        [
            ("baseline_temperature", "45"),
            ("warning_delta", "15"),
            ("critical_delta", "25"),
            ("notification_cooldown_minutes", "10"),
        ],
    )

    now = iso_now()
    username = current_app.config["ADMIN_USERNAME"]
    password_hash = (
        generate_password_hash(current_app.config["ADMIN_PASSWORD"])
        if current_app.config.get("ADMIN_PASSWORD")
        else current_app.config["ADMIN_PASSWORD_HASH"]
    )
    existing_admin = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if existing_admin:
        db.execute(
            """UPDATE users SET password_hash = ?, display_name = '시스템 관리자',
                      role = 'admin', active = 1 WHERE id = ?""",
            (password_hash, existing_admin["id"]),
        )
    else:
        db.execute(
            """INSERT INTO users
               (username, password_hash, display_name, role, active, created_at)
               VALUES (?, ?, '시스템 관리자', 'admin', 1, ?)""",
            (username, password_hash, now),
        )
    db.execute("DELETE FROM users WHERE username <> ?", (username,))

    db.execute(
        """INSERT OR IGNORE INTO cameras
           (camera_id, name, location, connected, base_temperature)
           VALUES ('FLIR-A50-01', 'FLIR A50 Bi-spectrum', 'ROBOT_01', 1, 62.0)"""
    )
    db.execute("DELETE FROM cameras WHERE camera_id <> 'FLIR-A50-01'")
    db.execute(
        """UPDATE cameras SET name = 'FLIR A50 Bi-spectrum', location = 'ROBOT_01',
                  connected = 1, base_temperature = 62.0
           WHERE camera_id = 'FLIR-A50-01'"""
    )
    db.commit()

    if db.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 0:
        seed_readings(db)


def get_monitoring_config(db: sqlite3.Connection | None = None) -> dict:
    db = db or get_db()
    values = dict(db.execute("SELECT key, value FROM settings").fetchall())
    baseline = float(values["baseline_temperature"])
    warning_delta = float(values["warning_delta"])
    critical_delta = float(values["critical_delta"])
    return {
        "baseline": baseline,
        "warning_delta": warning_delta,
        "critical_delta": critical_delta,
        "warning": baseline + warning_delta,
        "critical": baseline + critical_delta,
        "cooldown_minutes": int(float(values["notification_cooldown_minutes"])),
    }


def status_for(p95_temperature: float, config: dict) -> str:
    if p95_temperature >= config["critical"]:
        return "critical"
    if p95_temperature >= config["warning"]:
        return "warning"
    return "normal"


def temperature_sample(base: float, phase: float) -> dict:
    maximum = base + math.sin(phase) * 11 + random.uniform(-2.2, 2.2)
    p95 = maximum - random.uniform(2.0, 4.5)
    average = p95 - random.uniform(7.0, 11.0)
    minimum = average - random.uniform(5.0, 9.0)
    current = average + random.uniform(1.5, 4.0)
    return {"min": minimum, "average": average, "current": current, "p95": p95, "max": maximum}


def insert_reading(db: sqlite3.Connection, camera_id: int, sample: dict, status: str, captured_at: str) -> None:
    db.execute(
        """INSERT INTO readings
           (camera_id, current_temperature, min_temperature, max_temperature,
            average_temperature, p95_temperature, status, captured_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            camera_id,
            sample["current"],
            sample["min"],
            sample["max"],
            sample["average"],
            sample["p95"],
            status,
            captured_at,
        ),
    )


def seed_readings(db: sqlite3.Connection) -> None:
    config = get_monitoring_config(db)
    camera = db.execute("SELECT * FROM cameras LIMIT 1").fetchone()
    start = datetime.now() - timedelta(minutes=29)
    for minute in range(30):
        sample = temperature_sample(camera["base_temperature"], minute / 4)
        status = status_for(sample["p95"], config)
        insert_reading(
            db,
            camera["id"],
            sample,
            status,
            (start + timedelta(minutes=minute)).isoformat(timespec="seconds"),
        )
    db.commit()


def iso_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def login_required(view):
    @wraps(view)
    def wrapped(**kwargs):
        if "user_id" not in session:
            return redirect(url_for("login", next=request.path))
        return view(**kwargs)

    return wrapped


def validate_csrf() -> None:
    if not secrets.compare_digest(session.get("csrf_token", ""), request.form.get("csrf_token", "")):
        abort(400, "잘못된 요청입니다. 페이지를 새로고침해 주세요.")


def simulate_if_due() -> None:
    db = get_db()
    last = db.execute("SELECT captured_at FROM readings ORDER BY id DESC LIMIT 1").fetchone()
    interval = current_app.config["SIMULATION_INTERVAL"]
    if last and (datetime.now() - datetime.fromisoformat(last["captured_at"])).total_seconds() < interval:
        return

    config = get_monitoring_config(db)
    now = iso_now()
    for camera in db.execute("SELECT * FROM cameras").fetchall():
        previous = db.execute(
            "SELECT status FROM readings WHERE camera_id = ? ORDER BY id DESC LIMIT 1",
            (camera["id"],),
        ).fetchone()
        sample = temperature_sample(camera["base_temperature"], time.time() / 32 + camera["id"])
        status = status_for(sample["p95"], config)
        insert_reading(db, camera["id"], sample, status, now)

        transitioned = previous is None or previous["status"] != status
        if transitioned and status in ("warning", "critical"):
            cooldown_start = (datetime.now() - timedelta(minutes=config["cooldown_minutes"])).isoformat(timespec="seconds")
            recent = db.execute(
                "SELECT id FROM alerts WHERE camera_id = ? AND occurred_at >= ? LIMIT 1",
                (camera["id"], cooldown_start),
            ).fetchone()
            if not recent:
                label = "Critical 경보" if status == "critical" else "Warning 과열"
                db.execute(
                    """INSERT INTO alerts
                       (camera_id, level, max_temperature, p95_temperature, message,
                        occurred_at, telegram_sent)
                       VALUES (?, ?, ?, ?, ?, ?, 1)""",
                    (
                        camera["id"],
                        status,
                        sample["max"],
                        sample["p95"],
                        f"{camera['location']} {label} 상태 전이 감지",
                        now,
                    ),
                )
    db.execute("DELETE FROM readings WHERE id NOT IN (SELECT id FROM readings ORDER BY id DESC LIMIT 3000)")
    db.commit()


def camera_snapshot(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(
        """SELECT c.*, r.current_temperature, r.min_temperature, r.max_temperature,
                  r.average_temperature, r.p95_temperature, r.status, r.captured_at
           FROM cameras c
           JOIN readings r ON r.id = (
               SELECT id FROM readings WHERE camera_id = c.id ORDER BY id DESC LIMIT 1
           )
           ORDER BY c.camera_id"""
    ).fetchall()
    config = get_monitoring_config(db)
    cameras = []
    for row in rows:
        camera = dict(row)
        maximum = camera["max_temperature"]
        camera["hotspots"] = [
            {
                "id": "MOTOR-BASE",
                "name": "베이스 모터",
                "x": 79,
                "y": 69,
                "temperature": round(maximum, 1),
                "status": status_for(maximum, config),
            },
            {
                "id": "MOTOR-SHOULDER",
                "name": "어깨 모터",
                "x": 72,
                "y": 25,
                "temperature": round(maximum - 3.6, 1),
                "status": status_for(maximum - 3.6, config),
            },
            {
                "id": "MOTOR-WRIST",
                "name": "손목 모터",
                "x": 45,
                "y": 43,
                "temperature": round(maximum - 11.8, 1),
                "status": status_for(maximum - 11.8, config),
            },
        ]
        cameras.append(camera)
    return cameras


def register_routes(app: Flask) -> None:
    @app.before_request
    def load_user():
        g.user = None
        user_id = session.get("user_id")
        if user_id:
            g.user = get_db().execute(
                "SELECT id, username, display_name, role, active FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not g.user or not g.user["active"] or g.user["role"] != "admin":
                session.clear()
                return redirect(url_for("login"))
        session.setdefault("csrf_token", secrets.token_hex(16))

    @app.context_processor
    def inject_globals():
        return {"csrf_token": session.get("csrf_token", "")}

    @app.get("/")
    def index():
        return redirect(url_for("dashboard") if g.user else url_for("login"))

    @app.get("/favicon.ico")
    def favicon():
        return "", 204

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            validate_csrf()
            user = get_db().execute(
                "SELECT * FROM users WHERE username = ? AND role = 'admin'",
                (request.form.get("username", ""),),
            ).fetchone()
            if user and user["active"] and check_password_hash(user["password_hash"], request.form.get("password", "")):
                session.clear()
                session["user_id"] = user["id"]
                session["csrf_token"] = secrets.token_hex(16)
                return redirect(url_for("dashboard"))
            flash("아이디 또는 비밀번호를 확인해 주세요.", "error")
        return render_template("login.html")

    @app.post("/logout")
    @login_required
    def logout():
        validate_csrf()
        session.clear()
        return redirect(url_for("login"))

    @app.get("/dashboard")
    @login_required
    def dashboard():
        simulate_if_due()
        return render_template("dashboard.html", page="dashboard", config=get_monitoring_config())

    @app.get("/cameras")
    @login_required
    def cameras():
        simulate_if_due()
        return render_template("cameras.html", page="cameras")

    @app.get("/cameras/<camera_id>")
    @login_required
    def camera_detail(camera_id: str):
        camera = get_db().execute("SELECT * FROM cameras WHERE camera_id = ?", (camera_id,)).fetchone()
        if not camera:
            abort(404)
        return render_template("camera_detail.html", page="cameras", camera=camera)

    @app.get("/alerts")
    @login_required
    def alerts():
        rows = get_db().execute(
            """SELECT a.*, c.camera_id, c.location, u.display_name AS acknowledged_name
               FROM alerts a JOIN cameras c ON c.id = a.camera_id
               LEFT JOIN users u ON u.id = a.acknowledged_by
               ORDER BY a.occurred_at DESC LIMIT 200"""
        ).fetchall()
        return render_template("alerts.html", page="alerts", alerts=rows)

    @app.post("/alerts/<int:alert_id>/acknowledge")
    @login_required
    def acknowledge_alert(alert_id: int):
        validate_csrf()
        get_db().execute(
            """UPDATE alerts SET acknowledged = 1, acknowledged_by = ?, acknowledged_at = ?
               WHERE id = ?""",
            (g.user["id"], iso_now(), alert_id),
        )
        get_db().commit()
        flash("경고를 확인 처리했습니다.", "success")
        return redirect(url_for("alerts"))

    @app.route("/settings", methods=["GET", "POST"])
    @login_required
    def settings():
        db = get_db()
        if request.method == "POST":
            validate_csrf()
            try:
                baseline = float(request.form["baseline_temperature"])
                warning_delta = float(request.form["warning_delta"])
                critical_delta = float(request.form["critical_delta"])
                cooldown = int(request.form["notification_cooldown_minutes"])
                if not (0 <= baseline <= 250 and 0 < warning_delta < critical_delta <= 100 and 1 <= cooldown <= 1440):
                    raise ValueError
            except (ValueError, KeyError):
                flash("기준 온도, 상승 폭, 알림 쿨다운 값을 올바르게 입력해 주세요.", "error")
            else:
                db.executemany(
                    "UPDATE settings SET value = ? WHERE key = ?",
                    [
                        (str(baseline), "baseline_temperature"),
                        (str(warning_delta), "warning_delta"),
                        (str(critical_delta), "critical_delta"),
                        (str(cooldown), "notification_cooldown_minutes"),
                    ],
                )
                db.commit()
                flash("온도 분석 및 알림 기준을 저장했습니다.", "success")
        return render_template("settings.html", page="settings", config=get_monitoring_config(db))

    @app.get("/system")
    @login_required
    def system_info():
        return render_template("system_info.html", page="system")

    @app.get("/api/snapshot")
    @login_required
    def api_snapshot():
        simulate_if_due()
        db = get_db()
        cameras_data = camera_snapshot(db)
        config = get_monitoring_config(db)
        counts = {"normal": 0, "warning": 0, "critical": 0}
        for camera in cameras_data:
            counts[camera["status"]] += 1
        alerts_data = [
            dict(row)
            for row in db.execute(
                """SELECT a.id, a.level, a.max_temperature, a.p95_temperature,
                          a.message, a.occurred_at, a.acknowledged, a.telegram_sent,
                          c.camera_id, c.location
                   FROM alerts a JOIN cameras c ON c.id = a.camera_id
                   ORDER BY a.occurred_at DESC LIMIT 8"""
            ).fetchall()
        ]
        trend = [
            dict(row)
            for row in db.execute(
                """SELECT captured_at, ROUND(MAX(max_temperature), 1) AS max_temperature,
                          ROUND(AVG(average_temperature), 1) AS average_temperature,
                          ROUND(MAX(p95_temperature), 1) AS p95_temperature
                   FROM readings GROUP BY captured_at ORDER BY captured_at DESC LIMIT 30"""
            ).fetchall()
        ][::-1]
        return jsonify(
            cameras=cameras_data,
            counts=counts,
            thresholds=config,
            max_temperature=round(max(c["max_temperature"] for c in cameras_data), 1),
            average_temperature=round(sum(c["average_temperature"] for c in cameras_data) / len(cameras_data), 1),
            p95_temperature=round(max(c["p95_temperature"] for c in cameras_data), 1),
            alerts=alerts_data,
            trend=trend,
            system={
                "camera": "FLIR A50 Bi-spectrum",
                "thermal_resolution": "640 × 480",
                "rgb_resolution": "2592 × 1944",
                "capture_interval_seconds": 10,
                "experiment_id": "EXP001",
                "condition": "virtual",
                "telegram_mode": "simulation",
            },
            generated_at=iso_now(),
        )

    @app.get("/api/cameras/<camera_id>/history")
    @login_required
    def api_camera_history(camera_id: str):
        camera = get_db().execute("SELECT id FROM cameras WHERE camera_id = ?", (camera_id,)).fetchone()
        if not camera:
            abort(404)
        rows = get_db().execute(
            """SELECT current_temperature, min_temperature, max_temperature,
                      average_temperature, p95_temperature, status, captured_at
               FROM readings WHERE camera_id = ? ORDER BY id DESC LIMIT 60""",
            (camera["id"],),
        ).fetchall()
        return jsonify(readings=[dict(row) for row in rows][::-1])

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", code=403, message="관리자만 접근할 수 있는 페이지입니다."), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", code=404, message="요청한 페이지를 찾을 수 없습니다."), 404


app = create_app()


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
