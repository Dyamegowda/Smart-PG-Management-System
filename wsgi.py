"""Production WSGI entry point for Gunicorn."""
from app import app, init, require_manager_hash

require_manager_hash()
init()
