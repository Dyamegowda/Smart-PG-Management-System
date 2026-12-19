from queue import LifoQueue
from contextlib import suppress
import mysql.connector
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

# Only fixed SELECTs use this pool. Each slot owns a buffered cursor and
# its connection. Writes continue to use the resetting transaction pool.
def read_slots(size):
    slots = LifoQueue(maxsize=size)
    for _ in range(size):
        slots.put(None)
    return slots


_reads = read_slots(max(1, int(os.getenv('MYSQL_POOL_SIZE', '2' if os.getenv('PG_PRODUCTION') == '1' else '5'))))


def open_reader():
    conn = mysql.connector.connect(
        host=os.getenv('MYSQL_HOST','127.0.0.1'), port=int(os.getenv('MYSQL_PORT','3306')),
        user=os.getenv('MYSQL_USER','root'), password=os.getenv('MYSQL_PASSWORD',''),
        database=os.getenv('MYSQL_DB','smart_pg'), connection_timeout=10,
        autocommit=True, **mysql_tls_options())
    try:
        return conn, conn.cursor(dictionary=True, buffered=True)
    except Exception:
        conn.close()
        raise


def read_batch(statements, args=()):
    """Send trusted SELECTs together. Only parameters can contain user input."""
    if not statements or any(not q.lstrip().upper().startswith('SELECT ') or ';' in q for q in statements):
        raise ValueError('Expected individual SELECT statements')
    statement = '; '.join(statements)
    for attempt in range(2):
        slot = _reads.get(timeout=10)
        reused = slot is not None
        try:
            if slot is None:
                slot = open_reader()
            cursor = slot[1]
            cursor.execute(statement, args)
            results = [cursor.fetchall()]
            while cursor.nextset():
                results.append(cursor.fetchall())
            if len(results) != len(statements):
                raise RuntimeError('Incomplete MySQL read')
            return results
        except Exception as exc:
            if slot is not None:
                with suppress(Exception):
                    slot[0].close()
                slot = None
            # Retry a dropped idle connection once, never replay a write.
            if attempt or not reused or getattr(exc, 'errno', None) not in (2006, 2013, 2055, 4031):
                raise
        finally:
            _reads.put(slot)


def query(statement, args=()):
    return read_batch([statement], args)[0]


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
