"""Local Windows entry point. Database credentials stay in this process."""
import getpass
import argparse
import ssl
from urllib.parse import urlsplit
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


def cloud_settings(path):
    """Read the simple KEY=value export, including a quoted multiline PEM."""
    lines = iter(Path(path).read_text(encoding="utf-8-sig").splitlines())
    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key.isidentifier() or key in values:
            raise ValueError("Invalid or repeated environment entry.")
        if value.startswith(('"', "'")):
            quote = value[0]
            if key == "MYSQL_SSL_CA_PEM":
                while not value[1:].endswith(quote):
                    more = next(lines, None)
                    if more is None:
                        raise ValueError("Incomplete CA certificate.")
                    value += "\n" + more.rstrip()
            if not value[1:].endswith(quote):
                raise ValueError("Unclosed quote.")
            value = value[1:-1]
        values[key] = value
    required = ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DB",
                "MYSQL_SSL_CA_PEM", "MONGO_URI", "MONGO_DB", "PG_MANAGER_HASH")
    for key in required:
        if not values.get(key) or "REPLACE_WITH_" in values[key]:
            raise ValueError(f"Missing or incomplete {key}.")
    if not values["MYSQL_HOST"].lower().endswith(".aivencloud.com") or not 1 <= int(values["MYSQL_PORT"]) <= 65535:
        raise ValueError("Check the Aiven hostname and port.")
    uri = urlsplit(values["MONGO_URI"])
    if (uri.scheme != "mongodb+srv" or not (uri.hostname or "").endswith(".mongodb.net")
            or not uri.username or not uri.password):
        raise ValueError("Use the authenticated Atlas SRV connection string.")
    if values["MYSQL_DB"] != "smart_pg" or values["MONGO_DB"] != "smart_pg":
        raise ValueError("Both database names must be smart_pg.")
    values["MYSQL_SSL_CA_PEM"] = values["MYSQL_SSL_CA_PEM"].replace("\\n", "\n")
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=values["MYSQL_SSL_CA_PEM"])
    # Keep local HTTP cookies and session signing independent from Render.
    return {key: values[key] for key in required}


def prepare_cloud(path):
    if not path:
        from tkinter import Tk, filedialog
        root = Tk()
        root.withdraw()
        try:
            path = filedialog.askopenfilename(title="Choose your private Render environment file",
                                              filetypes=[("Environment file", "*.env"), ("All files", "*.*")])
        finally:
            root.destroy()
        if not path:
            raise SystemExit("Cloud launch cancelled.")
    try:
        settings = cloud_settings(path)
    except (ValueError, OSError) as exc:
        # A malformed URI or certificate can contain secrets in its error message.
        if isinstance(exc, ValueError) and str(exc).startswith("Missing or incomplete "):
            raise SystemExit(str(exc)) from None
        raise SystemExit("Check the private .env file, Aiven CA, Atlas URI and smart_pg database names.") from None
    os.environ.update(settings)
    for key in ("MYSQL_SSL_CA", "SECRET_KEY", "PG_PRODUCTION"):
        os.environ.pop(key, None)
    os.environ["MYSQL_POOL_SIZE"] = "2"
    from manager_auth import require_manager_hash
    require_manager_hash()
    from db import one, mongo
    counts = one("SELECT COUNT(*) AS total FROM residents")
    complaints = mongo.complaints.count_documents({})
    feedback = mongo.feedback.count_documents({})
    print("SHARED CLOUD - changes here affect live records.")
    print(f"Aiven smart_pg: {counts['total']} residents | Atlas smart_pg: {complaints} complaints, {feedback} feedback")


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
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud", nargs="?", const="", help="Choose a private Render .env or supply its path")
    args = parser.parse_args()
    try:
        if args.cloud is not None:
            prepare_cloud(args.cloud)
        else:
            print("Standard mode. Use run.cmd --cloud to select your Render databases.")
            prepare()
    except mysql.connector.Error as e:
        raise SystemExit(f"MySQL setup failed ({e.errno}). Check your MySQL service, credentials and schema permissions.")
    except PyMongoError:
        raise SystemExit("MongoDB setup failed. Check the Atlas IP access list and MONGO_URI.") from None
    from app import app
    port = int(os.getenv("PORT", "5000"))
    url = f"http://127.0.0.1:{port}/login"
    print("Smart PG is ready at", url)
    threading.Timer(1, webbrowser.open, args=[url]).start()
    app.run(host="127.0.0.1", port=port, debug=False)

