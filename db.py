import os
import atexit
import tempfile
from pathlib import Path
from functools import lru_cache
from contextlib import contextmanager
from datetime import datetime, timezone
import mysql.connector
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


def connect():
    return mysql.connector.connect(host=os.getenv('MYSQL_HOST','127.0.0.1'), port=int(os.getenv('MYSQL_PORT','3306')),
        user=os.getenv('MYSQL_USER','root'), password=os.getenv('MYSQL_PASSWORD',''), database=os.getenv('MYSQL_DB','smart_pg'), connection_timeout=10, **mysql_tls_options())

@contextmanager
def sql(write=False):
    conn=connect(); cur=conn.cursor(dictionary=True, buffered=True); locked=False
    try:
        if write:
            cur.execute("SELECT GET_LOCK('smart_pg_write_v1', 10) AS ok")
            locked=cur.fetchone()['ok']==1
            if not locked: raise ValueError('Database busy; please retry.')
        yield cur
        if write: conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        if locked:
            cur.execute("SELECT RELEASE_LOCK('smart_pg_write_v1')"); cur.fetchone()
        cur.close(); conn.close()

def query(statement, args=()):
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
