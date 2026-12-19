from contextvars import ContextVar
from functools import wraps
import os
import atexit
import tempfile
from pathlib import Path
from functools import lru_cache
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock
from mysql.connector.pooling import MySQLConnectionPool
from pymongo import MongoClient, ASCENDING
from gridfs import GridFS

client = MongoClient(os.getenv('MONGO_URI','mongodb://127.0.0.1:27017'), serverSelectionTimeoutMS=4000)
mongo = client[os.getenv('MONGO_DB','smart_pg')]
files = GridFS(mongo)

@lru_cache(maxsize=1)
def mysql_tls_options():
    ca = os.getenv('MYSQL_SSL_CA')
    pem = os.getenv('MYSQL_SSL_CA_PEM')
    if pem and not ca:
        with tempfile.NamedTemporaryFile(mode='w', encoding='ascii', suffix='.pem', delete=False) as f:
            f.write(pem)
            ca = f.name
        atexit.register(Path(ca).unlink, missing_ok=True)
    if ca:
        return dict(ssl_ca=ca, ssl_verify_cert=True, ssl_verify_identity=True)
    if os.getenv('PG_PRODUCTION') == '1':
        raise RuntimeError('Set MYSQL_SSL_CA or MYSQL_SSL_CA_PEM for a verified cloud MySQL connection.')
    return {}


_pool = None
_pool_lock = Lock()


def connect():
    # One pool per Gunicorn worker. The default production worker has two
    # threads, so two connections per worker are enough for the web routes.
    # Every returned connection is reset before another request can use it.
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                size = int(os.getenv('MYSQL_POOL_SIZE', '2' if os.getenv('PG_PRODUCTION') == '1' else '5'))
                _pool = MySQLConnectionPool(
                    pool_name='smart_pg', pool_size=size, pool_reset_session=True,
                    host=os.getenv('MYSQL_HOST','127.0.0.1'), port=int(os.getenv('MYSQL_PORT','3306')),
                    user=os.getenv('MYSQL_USER','root'), password=os.getenv('MYSQL_PASSWORD',''),
                    database=os.getenv('MYSQL_DB','smart_pg'), connection_timeout=10,
                    **mysql_tls_options())
    return _pool.get_connection()

@contextmanager
def sql(write=False):
    conn=connect(); cur=None; locked=False
    try:
        cur=conn.cursor(dictionary=True, buffered=True)
        if write:
            cur.execute("SELECT GET_LOCK('smart_pg_write_v1', 10) AS ok")
            locked=cur.fetchone()['ok']==1
            if not locked: raise ValueError('Database busy; please retry.')
        yield cur
        if write: conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        try:
            if locked:
                cur.execute("SELECT RELEASE_LOCK('smart_pg_write_v1')"); cur.fetchone()
        finally:
            try:
                if cur is not None: cur.close()
            finally:
                conn.close()

_page_cursor = ContextVar('page_cursor', default=None)


def grouped_reads(view):
    """Share one buffered cursor only within an authenticated read-only view."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        with sql() as cursor:
            token = _page_cursor.set(cursor)
            try:
                return view(*args, **kwargs)
            finally:
                _page_cursor.reset(token)
    return wrapped


def query(statement, args=()):
    cursor = _page_cursor.get()
    if cursor is not None:
        cursor.execute(statement, args)
        return cursor.fetchall()
    with sql() as c:
        c.execute(statement,args); return c.fetchall()

def one(statement,args=()):
    rows=query(statement,args); return rows[0] if rows else None

def stamp(): return datetime.now(timezone.utc)

def init():
    query('SELECT 1')
    client.admin.command('ping')
    mongo.profiles.create_index('resident_id',unique=True)
    mongo.complaints.create_index([('resident_id',ASCENDING),('created_at',ASCENDING)])
    mongo.feedback.create_index('resident_id')
    mongo.activity.create_index('created_at')
    mongo['fs.files'].create_index([('metadata.resident_id',ASCENDING),('metadata.kind',ASCENDING)])
