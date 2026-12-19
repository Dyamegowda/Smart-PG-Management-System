"""Local Windows entry point. Database credentials stay in this process."""
import getpass
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import mysql.connector
from pymongo.errors import PyMongoError
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parent


def ensure_service(service, port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return
    except OSError:
        if sys.platform == "win32":
            subprocess.run(["net.exe", "start", service], check=False)


def configure_manager():
    folder = ROOT / "instance"
    path = folder / "manager.hash"
    # The private local hash takes precedence over stale environment credentials.
    if not path.exists() and os.getenv("PG_MANAGER_HASH"):
        return
    if not path.exists():
        print("First sign-in setup for the sole manager, Gowda.")
        while True:
            password = getpass.getpass("Create a manager password (8+ characters): ")
            if 8 <= len(password) <= 128 and password.strip() and password == getpass.getpass("Confirm manager password: "):
                break
            print("Enter matching passwords of at least eight characters.")
        folder.mkdir(exist_ok=True)
        with path.open("x", encoding="ascii") as output:
            output.write(generate_password_hash(password))
    os.environ["PG_MANAGER_HASH"] = path.read_text(encoding="ascii").strip()


def prepare():
    if os.getenv("MYSQL_HOST","127.0.0.1") == "127.0.0.1" and os.getenv("MYSQL_PORT","3306") == "3306":
        ensure_service("MySQL2610", 3306)
    if not os.getenv("MONGO_URI"):
        ensure_service("MongoDB", 27017)
    if "MYSQL_PASSWORD" not in os.environ:
        os.environ["MYSQL_PASSWORD"] = getpass.getpass("MySQL password for " + os.getenv("MYSQL_USER","root") + ": ")
    from db import init, client
    client.admin.command("ping")
    if (os.getenv("MYSQL_HOST","127.0.0.1") in ("127.0.0.1", "localhost")
            and os.getenv("MYSQL_PORT","3306") == "3306"
            and os.getenv("MYSQL_DB","smart_pg") == "smart_pg"):
        conn = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST","127.0.0.1"), port=int(os.getenv("MYSQL_PORT","3306")),
            user=os.getenv("MYSQL_USER","root"), password=os.environ["MYSQL_PASSWORD"],
            connection_timeout=5)
        try:
            with conn.cursor() as cur:
                for statement in (ROOT/"schema.sql").read_text(encoding="utf-8-sig").split(";"):
                    if statement.strip():
                        cur.execute(statement)
            conn.commit()
        finally:
            conn.close()
    init()
    configure_manager()


if __name__ == "__main__":
    try:
        prepare()
    except mysql.connector.Error as e:
        raise SystemExit(f"MySQL setup failed ({e.errno}). Check your MySQL service, credentials and schema permissions.")
    except PyMongoError:
        raise SystemExit("MongoDB setup failed. Check the MongoDB service and MONGO_URI.")
    from app import app
    port = int(os.getenv("PORT", "5000"))
    url = f"http://127.0.0.1:{port}/login"
    print("Smart PG is ready at", url)
    threading.Timer(1, webbrowser.open, args=[url]).start()
    app.run(host="127.0.0.1", port=port, debug=False)

