from hashlib import sha256
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os, io, secrets, re, hmac
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import wraps
from time import perf_counter
from flask import Flask, render_template, request, redirect, url_for, flash, abort, send_file, session, g
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from bson import ObjectId
from gridfs import GridOut
from threading import Lock
from PIL import Image, ImageOps
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
import qrcode
from db import read_batch, sql, query, one, mongo, files, stamp, init
from manager_auth import MANAGER_USERNAME, manager_hash, require_manager_hash
from werkzeug.middleware.proxy_fix import ProxyFix

app=Flask(__name__)
app.jinja_env.globals['assets'] = {
    name: sha256((Path(app.static_folder) / name).read_bytes()).hexdigest()[:12]
    for name in ('style.css', 'refresh.js')
}
app.config.update(SECRET_KEY=os.getenv('SECRET_KEY') or secrets.token_hex(32), MAX_CONTENT_LENGTH=12*1024*1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
if os.getenv('PG_PRODUCTION') == '1':
    if len(os.getenv('SECRET_KEY', '')) < 32 or not os.getenv('PG_MANAGER_HASH'):
        raise RuntimeError('Production requires SECRET_KEY and PG_MANAGER_HASH.')
    require_manager_hash()
    app.config['SESSION_COOKIE_SECURE'] = True
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_for=1)
login=LoginManager(app); login.login_view='signin'
RATES={2:5500,3:4750,4:4500}
CATEGORIES=['Water','Food','Electricity','Wi-Fi','Cleanliness','Maintenance','Other']
RATINGS=['Food','Cleanliness','Water','Wi-Fi','Maintenance','Overall']
DOC_TYPES=['Masked Aadhaar','College / Employee ID','Rental agreement','Other']
METHODS=['Cash','UPI','Bank']
PROFILE_FIELDS=['address','guardian','guardian_phone','emergency','organization']

class User(UserMixin):
    def __init__(self, id, name, manager=False): self.id=str(id); self.name=name; self.manager=manager

def auth_version(uid, password_hash):
    # Signed session marker changes whenever the account password changes.
    return hmac.new(app.secret_key.encode(), f'{uid}:{password_hash}'.encode(), 'sha256').hexdigest()

def session_matches(uid, password_hash):
    return bool(password_hash) and hmac.compare_digest(
        session.get('auth_version', ''), auth_version(uid, password_hash))

@login.user_loader
def load_user(uid):
    if uid=='manager':
        if session_matches(uid, manager_hash()): return User(uid,MANAGER_USERNAME,True)
    if uid.isdigit():
        if request.endpoint in ('portal', 'portal_feedback'):
            statement = ACTIVE_SQL.replace('SELECT r.id,', 'SELECT r.password_hash,r.id,', 1)
            r = one(statement + ' WHERE r.id=%s AND r.active=1', (int(uid),))
            if r and session_matches(uid, r.pop('password_hash')):
                g.portal_resident = r
                return User(r['id'], r['name'])
            session.pop('auth_version', None)
            return None
        r=one('SELECT id,name,password_hash FROM residents WHERE id=%s AND active=1',(int(uid),))
        if r and session_matches(uid,r['password_hash']): return User(r['id'],r['name'])
    session.pop('auth_version', None)
    return None

def manager_only(fn):
    @wraps(fn)
    @login_required
    def wrapped(*a,**kw):
        if not current_user.manager: abort(403)
        return fn(*a,**kw)
    return wrapped

@app.context_processor
def globals_():
    if 'csrf' not in session: session['csrf']=secrets.token_hex(24)
    return dict(csrf=session['csrf'],today=date.today().isoformat(),month=date.today().strftime('%Y-%m'),categories=CATEGORIES,ratings=RATINGS,doc_types=DOC_TYPES,methods=METHODS)

@app.before_request
def csrf_check():
    g.request_started = perf_counter()
    if request.method=='POST' and not hmac.compare_digest(session.get('csrf','!').encode(),request.form.get('csrf','?').encode()): abort(400,'Invalid form token; reload the page.')

@app.after_request
def security_headers(r):
    r.headers['X-Content-Type-Options']='nosniff'; r.headers['X-Frame-Options']='DENY'
    if request.endpoint!='static': r.headers['Cache-Control']='no-store'
    elif request.args.get('v') and r.status_code == 200:
        r.headers['Cache-Control'] = 'public, max-age=86400'
    if hasattr(g, 'request_started'):
        r.headers['Server-Timing'] = f'app;dur={(perf_counter()-g.request_started)*1000:.1f}'
    if request.endpoint == 'mutate' and r.status_code in (302, 303):
        invalidate_views()
    if hasattr(g, 'snapshot_hit'):
        r.headers['Server-Timing'] += ', snapshot;desc="' + ('hit' if g.snapshot_hit else 'fresh') + '"'
    if hasattr(g, 'sql_ms'):
        r.headers['Server-Timing'] += f', mysql;dur={g.sql_ms:.1f}'
    return r

def text(k, limit=250, required=True):
    v=request.form.get(k,'').strip()
    if (required and not v) or len(v)>limit: raise ValueError(f'Invalid {k.replace("_"," ")}.')
    return v

def integer(k, low=1, high=2147483647):
    try: v=int(request.form.get(k,''))
    except ValueError: raise ValueError(f'Invalid {k}.')
    if not low<=v<=high: raise ValueError(f'Invalid {k}.')
    return v

def choice(k, options):
    v=text(k)
    if v not in options: raise ValueError(f'Invalid {k}.')
    return v

def money(k, allow_zero=False):
    try: v=Decimal(request.form.get(k,''))
    except InvalidOperation: raise ValueError('Invalid amount.')
    if not v.is_finite() or v<0 or (not allow_zero and v==0) or v>99999999 or v.as_tuple().exponent < -2: raise ValueError('Invalid amount.')
    return v

def day(k):
    try: return date.fromisoformat(text(k,10))
    except ValueError: raise ValueError(f'Invalid {k}.')

def phone(k,required=True):
    v=text(k,25,required)
    if v and not re.fullmatch(r'[+0-9 ()-]{7,25}',v): raise ValueError('Invalid phone number.')
    return v

def oid(s):
    if not ObjectId.is_valid(s): raise ValueError('Invalid record ID.')
    return ObjectId(s)

def fetch(c, statement, args=()):
    c.execute(statement,args); return c.fetchone()

def require(c,statement,args=(),message='Record not found.'):
    r=fetch(c,statement,args)
    if not r: raise ValueError(message)
    return r

def log(action, detail, rid=None):
    mongo.activity.insert_one(dict(actor=current_user.name, action=action, detail=detail, resident_id=rid, created_at=stamp()))

def res(rid):
    r=one('SELECT id,name,active FROM residents WHERE id=%s',(rid,))
    if not r: raise ValueError('Resident not found.')
    return r

ACTIVE_SQL='''SELECT r.id,r.name,r.email,r.phone,r.age,r.gender,r.joining,r.active,a.id assignment_id,b.id bed_id,b.label bed,rm.id room_id,rm.number room,rm.rent FROM residents r LEFT JOIN assignments a ON a.resident_id=r.id AND a.end_date IS NULL LEFT JOIN beds b ON b.id=a.bed_id LEFT JOIN rooms rm ON rm.id=b.room_id'''
BED_SQL='''SELECT b.id,b.label,rm.id room_id,rm.number room,rm.status,a.resident_id,r.name FROM beds b JOIN rooms rm ON rm.id=b.room_id LEFT JOIN assignments a ON a.bed_id=b.id AND a.end_date IS NULL LEFT JOIN residents r ON r.id=a.resident_id'''
BILL_SQL='''SELECT b.id,b.resident_id,r.name,b.month,b.amount,COALESCE(p.paid,0) paid,b.amount-COALESCE(p.paid,0) due FROM bills b JOIN residents r ON r.id=b.resident_id LEFT JOIN (SELECT bill_id,SUM(amount) paid FROM payments GROUP BY bill_id) p ON p.bill_id=b.id'''
HISTORY_SQL='''SELECT a.resident_id,r.name,rm.number room,b.label bed,a.start_date,a.end_date FROM assignments a JOIN residents r ON r.id=a.resident_id JOIN beds b ON b.id=a.bed_id JOIN rooms rm ON rm.id=b.room_id'''

RESIDENT_LIST = ACTIVE_SQL+' ORDER BY r.active DESC,r.name'
FREE_BEDS = BED_SQL+" WHERE rm.status='Active' AND a.id IS NULL ORDER BY rm.number,b.label"


def latest_photo(rid):
    photo = mongo['fs.files'].find_one({'metadata.kind':'photo', 'metadata.resident_id':rid},
                                       {'_id':1}, sort=[('uploadDate', -1)])
    return str(photo['_id']) if photo else None


def photos():
    d={}
    for f in mongo['fs.files'].find({'metadata.kind':'photo'}, {'metadata.resident_id':1}).sort('uploadDate',1): d[f['metadata']['resident_id']]=str(f['_id'])
    return d

def upload(field, rid, kind, category='', complaint_id=None):
    f=request.files.get(field)
    if not f or not f.filename: return None
    data=f.stream.read(8*1024*1024+1)
    if len(data)>8*1024*1024: raise ValueError('File exceeds 8 MB.')
    name=secure_filename(f.filename) or 'upload'; mime='application/pdf'
    if data.startswith(b'%PDF-') and kind=='document':
        if not name.lower().endswith('.pdf'): name+='.pdf'
    else:
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in ('JPEG','PNG') or im.width*im.height>16000000: raise ValueError('Use a JPG or PNG image up to 16 megapixels.')
                im=ImageOps.exif_transpose(im).convert('RGB'); im.thumbnail((1800,1800)); out=io.BytesIO(); im.save(out,'JPEG',quality=88); data=out.getvalue()
            mime='image/jpeg'; name=name.rsplit('.',1)[0]+'.jpg'
        except (OSError, Image.DecompressionBombError): raise ValueError('Only valid JPG, PNG, or (documents only) PDF files are accepted.')
    return files.put(data,filename=name,metadata={'resident_id':rid,'kind':kind,'category':category,'verified':False,'mime':mime,'complaint_id':complaint_id})

def profile_fields():
    return {k:(phone(k,False) if k in ('guardian_phone','emergency') else text(k,500,False)) for k in PROFILE_FIELDS}

def allocate(c,rid,bed,start):
    require(c,"SELECT b.id FROM beds b JOIN rooms rm ON rm.id=b.room_id WHERE b.id=%s AND rm.status='Active'",(bed,), 'Bed unavailable.')
    if fetch(c,'SELECT id FROM assignments WHERE bed_id=%s AND end_date IS NULL',(bed,)): raise ValueError('Bed already occupied.')
    c.execute('INSERT INTO assignments(resident_id,bed_id,start_date) VALUES (%s,%s,%s)',(rid,bed,start))

def form_resident():
    name=text('name',100); age=integer('age',16,120); gender=choice('gender',['Male','Female','Other','Prefer not to say']); p=phone('phone'); email=text('email',150).lower()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email): raise ValueError('Invalid email.')
    return name,age,gender,p,email

def check_password():
    p = request.form.get('password', '')
    if not 8 <= len(p) <= 128 or not p.strip():
        raise ValueError('Use a password of 8 to 128 characters.')
    if p != request.form.get('confirm_password', ''):
        raise ValueError('Passwords do not match.')
    return generate_password_hash(p)

@app.route('/login', methods=['GET', 'POST'])
def signin():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard' if current_user.manager else 'portal'))
    role = request.form.get('role') if request.method == 'POST' else request.args.get('role', 'resident')
    if role not in ('resident', 'manager'):
        abort(400)
    if request.method == 'POST':
        identity = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        user = None
        if role == 'manager':
            password_hash = manager_hash()
            if identity == MANAGER_USERNAME and password_hash and check_password_hash(password_hash, password):
                user = User('manager', MANAGER_USERNAME, True)
        else:
            resident = one('SELECT id, name, password_hash FROM residents WHERE email=%s AND active=1',
                           (identity.lower(),))
            if resident and check_password_hash(resident['password_hash'], password):
                user = User(resident['id'], resident['name'])
                password_hash = resident['password_hash']
        if user:
            session.clear()
            login_user(user)
            session['auth_version'] = auth_version(user.id, password_hash)
            return redirect(url_for('dashboard' if user.manager else 'portal'))
        flash('Check your account type and sign-in details.', 'error')
    return render_template('login.html', role=role)


@app.post('/logout')
@login_required
def signout():
    role = 'manager' if current_user.manager else 'resident'
    logout_user()
    session.clear()
    return redirect(url_for('signin', role=role))


# Keep MongoDB I/O bounded across requests. Each job completes its own cursor
# and uses only the thread-safe MongoClient, never Flask session state.
_dashboard_io = ThreadPoolExecutor(max_workers=4, thread_name_prefix='dashboard')


def complaint_counts():
    # Aggregate only the counts/scores required for the overview. No private
    # descriptions, names or uploaded file data are loaded here unnecessarily.
    return {d['_id']: d['n'] for d in mongo.complaints.aggregate([
        {'$group': {'_id': '$status', 'n': {'$sum': 1}}}])}


def rating_summary():
    return next(iter(mongo.feedback.aggregate([
        {'$group': {'_id': None, 'n': {'$sum': 1}, **{s: {'$avg': '$scores.'+s} for s in RATINGS}}}])), None)


def verified_categories():
    verified = {}
    for doc in mongo['fs.files'].find({'metadata.kind':'document', 'metadata.verified':True},
            {'_id':0, 'metadata.resident_id':1, 'metadata.category':1}):
        meta = doc['metadata']
        verified.setdefault(meta['resident_id'], set()).add(meta['category'])
    return verified


def recent_activity():
    return list(mongo.activity.find().sort('created_at', -1).limit(8))


# Cache only manager view data. Always render the current session's own HTML.
# The marker invalidates both Gunicorn workers on the same instance.
CACHE_SECONDS = 8
_snapshots = {}
_snapshot_lock = Lock()
_marker = Path(app.instance_path) / 'view-generation'


def generation():
    try:
        return _marker.read_bytes()
    except FileNotFoundError:
        return b'initial'
    except OSError:
        return None


def invalidate_views():
    with _snapshot_lock:
        _snapshots.clear()
        try:
            _marker.parent.mkdir(exist_ok=True)
            _marker.write_bytes(secrets.token_bytes(16))
        except OSError:
            app.logger.warning('Cannot invalidate other workers. Snapshots expire in eight seconds.')


def manager_view(template):
    """Use a bounded snapshot only for the unfiltered first page."""
    def decorate(load):
        @wraps(load)
        def show():
            partial = request.headers.get('X-SmartPG-Refresh') == '1'
            force = (partial or request.cache_control.no_cache or
                     request.cache_control.max_age == 0 or '_flashes' in session)
            now = perf_counter()
            token = generation() if not request.args else None
            data = None
            if token is not None and not force:
                with _snapshot_lock:
                    entry = _snapshots.get(template)
                    if entry and entry[0] == token and now < entry[1]:
                        data = entry[2]
            g.snapshot_hit = data is not None
            if data is None:
                data = load()
                if token is not None:
                    with _snapshot_lock:
                        if generation() == token:
                            _snapshots[template] = (token, now + CACHE_SECONDS, data)
            return render_template(template, partial=partial, **data)
        return show
    return decorate


@app.get('/')
@login_required
def dashboard():
    if not current_user.manager: return redirect(url_for('portal'))
    return dashboard_view()


@manager_view('dashboard.html')
def dashboard_view():
    today = date.today()
    tasks = [_dashboard_io.submit(fn) for fn in
             (complaint_counts, rating_summary, verified_categories, recent_activity)]
    # One outbound request, with values bound separately by the driver.
    sql_start = perf_counter()
    counts, active, totals, payments = read_batch([
        """SELECT (SELECT COUNT(*) FROM rooms WHERE status<>'Archived') room_count,
            COUNT(*) total_beds, COALESCE(SUM(a.resident_id IS NOT NULL),0) occupied,
            COALESCE(SUM(a.resident_id IS NULL AND rm.status='Active'),0) vacant
            FROM beds b JOIN rooms rm ON rm.id=b.room_id
            LEFT JOIN assignments a ON a.active_bed=b.id WHERE rm.status<>'Archived'""",
        """SELECT r.id, EXISTS(SELECT 1 FROM leaves l WHERE l.resident_id=r.id
            AND l.start_date<=CURDATE() AND (l.actual IS NULL OR l.actual>CURDATE())) onleave
            FROM residents r WHERE r.active=1""",
        """SELECT COALESCE(SUM(b.amount-COALESCE(p.paid,0)),0) due
            FROM bills b LEFT JOIN (SELECT bill_id,SUM(amount) paid FROM payments GROUP BY bill_id) p
            ON p.bill_id=b.id WHERE b.month<=%s""",
        "SELECT DATE_FORMAT(paid_at,'%Y-%m') m,SUM(amount) total FROM payments GROUP BY m ORDER BY m DESC LIMIT 12"
    ], (today,))
    occupancy, due = counts[0], totals[0]['due']
    payments.reverse()
    g.sql_ms = (perf_counter() - sql_start) * 1000
    complaints, feedback, verified, logs = (task.result() for task in tasks)
    pending_docs = sum(not set(DOC_TYPES[:3]).issubset(verified.get(r['id'], set())) for r in active)
    onleave = sum(bool(r['onleave']) for r in active)
    occupied, vacant, beds = (int(occupancy[k]) for k in ('occupied','vacant','total_beds'))
    monthly = next((p['total'] for p in payments if p['m']==today.strftime('%Y-%m')), 0)
    stats=[('Rooms',occupancy['room_count']),('Total beds',beds),('Current residents',len(active)),('Vacant beds',vacant),('Monthly collection',f"₹{monthly:,.2f}"),('Pending rent',f"₹{due:,.2f}"),('Pending complaints',sum(n for status,n in complaints.items() if status!='Resolved')),('Residents with pending documents',pending_docs),('Residents on leave',onleave),('Food headcount',len(active)-onleave),('Average feedback',f"{feedback['Overall']:.1f}/5" if feedback else '-')]
    charts=[dict(title='Monthly revenue',labels=[p['m'] for p in payments],values=[float(p['total']) for p in payments]),dict(title='Occupancy',labels=['Occupied','Available','Unavailable'],values=[occupied,vacant,beds-occupied-vacant]),dict(title='Complaints',labels=['Pending','In progress','Resolved'],values=[complaints.get(s,0) for s in ['Pending','In progress','Resolved']]),dict(title='Feedback / 5',labels=RATINGS,values=[round(feedback[s],2) if feedback else 0 for s in RATINGS])]
    return dict(stats=stats, charts=charts, logs=logs)

@app.get('/rooms')
@manager_only
@manager_view('rooms.html')
def rooms_page():
    pictures = _dashboard_io.submit(photos)
    rooms, beds, history = read_batch(['SELECT * FROM rooms ORDER BY number',
        BED_SQL+' ORDER BY rm.number,b.label', HISTORY_SQL+' ORDER BY a.id DESC'])
    return dict(rooms=rooms, beds=beds, photos=pictures.result(), history=history, rates=RATES)

@app.get('/residents')
@manager_only
@manager_view('residents.html')
def residents_page():
    pictures = _dashboard_io.submit(photos)
    categories = _dashboard_io.submit(verified_categories)
    rows, beds = read_batch([RESIDENT_LIST, FREE_BEDS])
    q=request.args.get('q','').lower().strip()
    if q: rows=[r for r in rows if any(q in str(r.get(k) or '').lower() for k in ('name','phone','email','room','id'))]
    verified = categories.result()
    required = set(DOC_TYPES[:3])
    pending = {r['id'] for r in rows if not required.issubset(verified.get(r['id'], set()))}
    return dict(rows=rows,beds=beds,photos=pictures.result(),q=q,pending=pending)

@app.get('/residents/<int:rid>')
@manager_only
def profile(rid):
    info = _dashboard_io.submit(mongo.profiles.find_one, {'resident_id':rid})
    picture = _dashboard_io.submit(latest_photo, rid)
    documents = _dashboard_io.submit(lambda: list(mongo['fs.files'].find(
        {'metadata.resident_id':rid,'metadata.kind':'document'}).sort('uploadDate',-1)))
    rows, beds, history = read_batch([ACTIVE_SQL+' WHERE r.id=%s', FREE_BEDS,
        HISTORY_SQL+' WHERE a.resident_id=%s ORDER BY a.id DESC'], (rid, rid))
    if not rows: abort(404)
    docs = documents.result()
    return render_template('profile.html',r=rows[0],p=info.result() or {},docs=docs,
                           photo=picture.result(),beds=beds,history=history,missing=[d for d in DOC_TYPES[:3] if not any(f['metadata']['category']==d and f['metadata']['verified'] for f in docs)])

PAGE_SIZE = 50


def page_offset():
    page = request.args.get('page', 1, type=int)
    if not 1 <= page <= 1000000:
        abort(404)
    return (page - 1) * PAGE_SIZE


def page_links(rows, offset, **filters):
    page = offset // PAGE_SIZE + 1
    return dict(previous_url=url_for(request.endpoint, page=page-1, **filters) if page > 1 else None,
                next_url=url_for(request.endpoint, page=page+1, **filters) if len(rows)>PAGE_SIZE else None)


@app.get('/rent')
@manager_only
@manager_view('rent.html')
def rent():
    offset = page_offset()
    payments, deposits, residents, bills = read_batch([
        """SELECT p.*,b.month,r.name FROM payments p JOIN bills b ON p.bill_id=b.id
           JOIN residents r ON r.id=b.resident_id ORDER BY p.id DESC LIMIT %s OFFSET %s""",
        'SELECT d.*,r.name FROM deposits d JOIN residents r ON r.id=d.resident_id ORDER BY d.id DESC',
        RESIDENT_LIST, BILL_SQL+' ORDER BY b.month DESC,r.name'], (PAGE_SIZE+1, offset))
    balances = {}
    for d in deposits:
        rid = d['resident_id']
        balances[rid] = balances.get(rid, 0) + (d['amount'] if d['kind']=='Received' else -d['amount'])
    return dict(residents=residents, bills=bills,
                           payments=payments[:PAGE_SIZE], deposits=deposits, balances=balances,
                           **page_links(payments, offset))


def history_page(collection, filters, offset):
    return list(collection.find(filters).sort([('created_at', -1), ('_id', -1)])
                .skip(offset).limit(PAGE_SIZE+1))


@app.get('/complaints')
@manager_only
@manager_view('complaints.html')
def complaints_page():
    filters={}; status=request.args.get('status',''); category=request.args.get('category',''); room=request.args.get('room','')
    if status: filters['status']=status
    if category: filters['category']=category
    if room.isdigit(): filters['room_id']=int(room)
    offset = page_offset()
    history = _dashboard_io.submit(history_page, mongo.complaints, filters, offset)
    rooms = query('SELECT id,number FROM rooms ORDER BY number')
    rows = history.result()
    choices = dict(status=status, category=category, room=room)
    return dict(items=rows[:PAGE_SIZE],
                           rooms=rooms,
                           **choices, **page_links(rows, offset, **choices))

@app.get('/feedback')
@manager_only
@manager_view('feedback.html')
def feedback_page():
    items = list(mongo.feedback.find().sort('created_at', -1))
    averages = {name: round(sum(item['scores'][name] for item in items) / len(items), 1)
                for name in RATINGS} if items else {}
    return dict(items=items, averages=averages)


@app.get('/activity')
@manager_only
@manager_view('activity.html')
def activity():
    offset = page_offset()
    rows = history_page(mongo.activity, {}, offset)
    return dict(logs=rows[:PAGE_SIZE], **page_links(rows, offset))

@app.get('/visitors')
@manager_only
@manager_view('visitors.html')
def visitors():
    residents, items = read_batch([RESIDENT_LIST, 'SELECT v.*,r.name resident FROM visitors v JOIN residents r ON r.id=v.resident_id ORDER BY v.id DESC'])
    return dict(residents=residents, items=items)

@app.get('/leave')
@manager_only
@manager_view('leave.html')
def leave():
    residents, items = read_batch([RESIDENT_LIST, 'SELECT l.*,r.name resident FROM leaves l JOIN residents r ON r.id=l.resident_id ORDER BY l.id DESC'])
    return dict(residents=residents, items=items)

@app.get('/portal/feedback')
@login_required
def portal_feedback():
    return resident_service(True)


@app.get('/portal')
@login_required
def portal():
    return resident_service(False)


def resident_service(feedback_view):
    if current_user.manager:
        return redirect(url_for('dashboard'))
    rid = int(current_user.id)
    resident = g.get('portal_resident')
    if not resident:
        abort(403)
    collection = mongo.feedback if feedback_view else mongo.complaints
    items = list(collection.find({'resident_id': rid}).sort('created_at', -1))
    return render_template('portal.html', partial=request.headers.get('X-SmartPG-Refresh') == '1', r=resident, feedback_view=feedback_view, items=items)


MANAGER_ACTIONS = {
    'room_add': 'rooms_page', 'room_edit': 'rooms_page', 'resident_add': 'residents_page',
    'bill_add': 'rent', 'bill_batch': 'rent', 'payment': 'rent', 'deposit': 'rent',
    'complaint_update': 'complaints_page', 'visitor_add': 'visitors', 'visitor_exit': 'visitors',
    'leave_add': 'leave', 'leave_return': 'leave',
    **{name: 'profile' for name in ('resident_edit', 'resident_password', 'transfer', 'moveout', 'reactivate',
                                  'document_add', 'document_verify', 'document_delete', 'photo', 'photo_delete')}
}
RESIDENT_ACTIONS = {'complaint_add': 'portal', 'feedback_add': 'portal_feedback'}


@app.post('/action/<action>')
@login_required
def mutate(action):
    allowed = MANAGER_ACTIONS if current_user.manager else RESIDENT_ACTIONS
    if action not in allowed:
        abort(403)
    rid = None
    target = allowed[action]

    try:
        if action=='room_add':
            number=text('number',20).upper(); cap=integer('capacity',2,4); rate=money('rent',True)
            with sql(True) as c:
                c.execute('INSERT INTO rooms(number,capacity,rent) VALUES (%s,%s,%s)',(number,cap,rate)); room_id=c.lastrowid
                c.executemany('INSERT INTO beds(room_id,label) VALUES (%s,%s)',[(room_id,f'B{i}') for i in range(1,cap+1)])
            detail=f'Room {number} created'
        elif action=='room_edit':
            id=integer('id'); number=text('number',20).upper(); status=choice('status',['Active','Maintenance','Archived']); rate=money('rent',True); cap=integer('capacity',2,4)
            with sql(True) as c:
                old=require(c,'SELECT * FROM rooms WHERE id=%s',(id,)); occupied=fetch(c,'SELECT COUNT(*) n FROM assignments a JOIN beds b ON a.bed_id=b.id WHERE b.room_id=%s AND a.end_date IS NULL',(id,))['n']
                if status!='Active' and occupied: raise ValueError('Transfer or move out occupants before maintenance/archive.')
                if cap<old['capacity']:
                    c.execute('SELECT id,label FROM beds WHERE room_id=%s',(id,)); extras=[b for b in c.fetchall() if int(b['label'][1:])>cap]
                    for b in extras:
                        if fetch(c,'SELECT id FROM assignments WHERE bed_id=%s LIMIT 1',(b['id'],)): raise ValueError('Cannot remove a bed with occupancy history.')
                        c.execute('DELETE FROM beds WHERE id=%s',(b['id'],))
                elif cap>old['capacity']: c.executemany('INSERT INTO beds(room_id,label) VALUES (%s,%s)',[(id,f'B{i}') for i in range(old['capacity']+1,cap+1)])
                c.execute('UPDATE rooms SET number=%s,capacity=%s,rent=%s,status=%s WHERE id=%s',(number,cap,rate,status,id))
            detail=f'Room {number} updated ({status})'
        elif action=='resident_add':
            fields=form_resident(); password=check_password(); joining=day('joining'); bed=integer('bed_id'); ext=profile_fields()
            if joining>date.today(): raise ValueError('Joining date cannot be in the future.')
            # Preflight Mongo before making the SQL write. Roll back SQL on upload failure.
            staged=None; rid=None
            try:
                with sql(True) as c:
                    c.execute('INSERT INTO residents(name,age,gender,phone,email,joining,password_hash) VALUES (%s,%s,%s,%s,%s,%s,%s)',(*fields,joining,password)); rid=c.lastrowid
                    allocate(c,rid,bed,joining)
                    staged=upload('photo',rid,'photo')
                    mongo.profiles.update_one({'resident_id':rid},{'$set':ext},upsert=True)
            except Exception:
                if staged: files.delete(staged)
                if rid: mongo.profiles.delete_one({'resident_id':rid})
                raise
            detail=f'{fields[0]} admitted to bed {bed}'
        elif action in ('resident_edit','resident_password','transfer','moveout','reactivate','document_add','document_verify','document_delete','photo','photo_delete'):
            rid=integer('rid'); r=res(rid); target='profile'
            if action=='resident_edit':
                fields=form_resident(); ext=profile_fields()
                with sql(True) as c:
                    c.execute('UPDATE residents SET name=%s,age=%s,gender=%s,phone=%s,email=%s WHERE id=%s',(*fields,rid))
                mongo.profiles.update_one({'resident_id':rid},{'$set':ext},upsert=True); detail=f'Profile updated: {fields[0]}'
            elif action=='resident_password':
                password_hash=check_password()
                with sql(True) as c:
                    require(c,'SELECT id FROM residents WHERE id=%s',(rid,))
                    c.execute('UPDATE residents SET password_hash=%s WHERE id=%s',(password_hash,rid))
                detail=f'Login password reset for {r["name"]}'
            elif action in ('transfer','moveout','reactivate'):
                with sql(True) as c:
                    current=fetch(c,'SELECT * FROM assignments WHERE resident_id=%s AND end_date IS NULL',(rid,))
                    if action=='reactivate':
                        if current: raise ValueError('Resident already allocated.')
                        allocate(c,rid,integer('bed_id'),date.today()); c.execute('UPDATE residents SET active=1 WHERE id=%s',(rid,))
                    else:
                        if not current: raise ValueError('No active assignment.')
                        c.execute('UPDATE assignments SET end_date=CURDATE() WHERE id=%s',(current['id'],))
                        if action=='transfer':
                            bed=integer('bed_id')
                            if bed==current['bed_id']: raise ValueError('Choose another bed.')
                            allocate(c,rid,bed,date.today())
                        else:
                            c.execute('UPDATE residents SET active=0 WHERE id=%s',(rid,)); c.execute('UPDATE leaves SET actual=GREATEST(CURDATE(),start_date) WHERE resident_id=%s AND actual IS NULL',(rid,)); c.execute('UPDATE visitors SET exit_at=NOW() WHERE resident_id=%s AND exit_at IS NULL',(rid,))
                detail=f'{r["name"]}: {action}'
            elif action in ('photo','document_add'):
                kind='photo' if action=='photo' else 'document'; category='' if kind=='photo' else choice('category',DOC_TYPES)
                old=list(mongo['fs.files'].find({'metadata.resident_id':rid,'metadata.kind':'photo'})) if kind=='photo' else []
                new=upload('file',rid,kind,category)
                if not new: raise ValueError('Select a file.')
                for f in old: files.delete(f['_id'])
                detail=f'{kind.title()} uploaded for {r["name"]}'
            else:
                id=oid(text('file_id')); kind='photo' if action=='photo_delete' else 'document'
                f=mongo['fs.files'].find_one({'_id':id,'metadata.resident_id':rid,'metadata.kind':kind})
                if not f: raise ValueError('File not found.')
                if action=='document_verify': mongo['fs.files'].update_one({'_id':id},{'$set':{'metadata.verified':choice('verified',['yes','no'])=='yes'}})
                else: files.delete(id)
                detail=f'{action.replace("_"," ")}: {r["name"]}'
        elif action in ('bill_add','bill_batch','payment','deposit'):
            with sql(True) as c:
                if action in ('bill_add','bill_batch'):
                    try: month=date.fromisoformat(text('month',7)+'-01')
                    except ValueError: raise ValueError('Invalid billing month.')
                    if action=='bill_add':
                        rid=integer('rid'); require(c,'SELECT id FROM residents WHERE id=%s',(rid,)); amount=money('amount',True); c.execute('INSERT INTO bills(resident_id,month,amount) VALUES (%s,%s,%s)',(rid,month,amount)); detail=f'Bill created for PG-{rid}'
                    else:
                        c.execute('''INSERT INTO bills(resident_id,month,amount) SELECT r.id,%s,rm.rent FROM residents r JOIN assignments a ON a.resident_id=r.id AND a.end_date IS NULL JOIN beds b ON b.id=a.bed_id JOIN rooms rm ON rm.id=b.room_id WHERE r.active=1 AND NOT EXISTS(SELECT 1 FROM bills x WHERE x.resident_id=r.id AND x.month=%s)''',(month,month)); detail=f'{c.rowcount} missing bills generated for {month:%Y-%m}'
                elif action=='payment':
                    bill=integer('bill_id'); amount=money('amount'); method=choice('method',METHODS); b=require(c,BILL_SQL+' WHERE b.id=%s',(bill,)); rid=b['resident_id']
                    if amount>b['due']: raise ValueError('Payment exceeds outstanding rent.')
                    c.execute('INSERT INTO payments(bill_id,amount,method) VALUES (%s,%s,%s)',(bill,amount,method)); detail=f'Rs. {amount} rent recorded for {b["name"]}'
                else:
                    rid=integer('rid'); require(c,'SELECT id FROM residents WHERE id=%s',(rid,)); amount=money('amount'); kind=choice('kind',['Received','Refunded']); method=choice('method',METHODS)
                    balance=fetch(c,"SELECT COALESCE(SUM(IF(kind='Received',amount,-amount)),0) balance FROM deposits WHERE resident_id=%s",(rid,))['balance']
                    if kind=='Refunded' and amount>balance: raise ValueError('Refund exceeds held deposit.')
                    c.execute('INSERT INTO deposits(resident_id,amount,kind,method) VALUES (%s,%s,%s,%s)',(rid,amount,kind,method)); detail=f'Deposit {kind.lower()} Rs. {amount}'
        elif action in ('complaint_add','feedback_add'):
            rid = int(current_user.id)
            r = one(ACTIVE_SQL+' WHERE r.id=%s AND r.active=1',(rid,))
            if not r: raise ValueError('Resident is not active.')
            if action=='complaint_add':
                cid=ObjectId(); category=choice('category',CATEGORIES); priority=choice('priority',['Low','Medium','High']); description=text('description',2000); evidence=upload('evidence',rid,'complaint',complaint_id=str(cid))
                try: mongo.complaints.insert_one(dict(_id=cid,resident_id=rid,resident=r['name'],room_id=r['room_id'],room=r['room'],category=category,priority=priority,description=description,status='Pending',remarks='',evidence=evidence,created_at=stamp(),resolved_at=None))
                except Exception:
                    if evidence: files.delete(evidence)
                    raise
                detail=f'{category} complaint submitted by {r["name"]}'
            else:
                scores={s:integer('score_'+str(i),1,5) for i,s in enumerate(RATINGS)}; mongo.feedback.insert_one(dict(resident_id=rid,resident=r['name'],scores=scores,comment=text('comment',2000,False),created_at=stamp())); detail=f'Feedback submitted by {r["name"]}'
        elif action=='complaint_update':
            cid=oid(text('id')); status=choice('status',['Pending','In progress','Resolved']); remarks=text('remarks',2000,False)
            if status=='Resolved' and not remarks: raise ValueError('Enter resolution remarks.')
            old=mongo.complaints.find_one({'_id':cid})
            if not old: raise ValueError('Complaint not found.')
            rid=old['resident_id']; mongo.complaints.update_one({'_id':cid},{'$set':{'status':status,'remarks':remarks,'resolved_at':(old.get('resolved_at') or stamp()) if status=='Resolved' else None}}); detail=f'{old["category"]} complaint: {status}'
        elif action in ('visitor_add','visitor_exit','leave_add','leave_return'):
            with sql(True) as c:
                if action in ('visitor_add','leave_add'):
                    rid=integer('rid'); require(c,'SELECT id FROM residents WHERE id=%s AND active=1',(rid,), 'Resident is not active.')
                    if action=='visitor_add': c.execute('INSERT INTO visitors(resident_id,name,phone,purpose) VALUES (%s,%s,%s,%s)',(rid,text('name',100),phone('phone'),text('purpose'))); detail=f'Visitor checked in for PG-{rid}'
                    else:
                        start=day('start'); expected=day('expected'); reason=text('reason')
                        if expected<start: raise ValueError('Expected return must be after departure.')
                        if fetch(c,'SELECT id FROM leaves WHERE resident_id=%s AND actual IS NULL',(rid,)): raise ValueError('An open leave already exists.')
                        c.execute('INSERT INTO leaves(resident_id,start_date,expected,reason) VALUES (%s,%s,%s,%s)',(rid,start,expected,reason)); detail=f'Leave recorded for PG-{rid}'
                elif action=='visitor_exit':
                    id=integer('id'); r=require(c,'SELECT * FROM visitors WHERE id=%s AND exit_at IS NULL',(id,)); rid=r['resident_id']; c.execute('UPDATE visitors SET exit_at=NOW() WHERE id=%s',(id,)); detail=f'Visitor {r["name"]} checked out'
                else:
                    id=integer('id'); actual=day('actual'); r=require(c,'SELECT * FROM leaves WHERE id=%s AND actual IS NULL',(id,)); rid=r['resident_id']
                    if not r['start_date']<=actual<=date.today(): raise ValueError('Return date must be between departure and today.')
                    c.execute('UPDATE leaves SET actual=%s WHERE id=%s',(actual,id)); detail=f'PG-{rid} returned from leave'
        else: abort(404)
        try: log(action.replace('_',' ').title(),detail,rid)
        except Exception: app.logger.exception('Activity log failed'); flash('Change saved, but activity logging failed. Check MongoDB.','error')
        else: flash(detail,'success')
    except ValueError as e: flash(str(e),'error')
    except Exception:
        app.logger.exception('Operation failed'); flash('Operation failed. Check database connections or duplicate records; review the record before retrying.','error')
    return redirect(url_for('profile',rid=rid) if target=='profile' and rid else url_for('residents_page' if target=='profile' else target))

@app.get('/file/<fid>')
@login_required
def media(fid):
    if not ObjectId.is_valid(fid): abort(404)
    id=ObjectId(fid); f=mongo['fs.files'].find_one({'_id':id})
    if not f: abort(404)
    m=f['metadata']
    if not current_user.manager and (m['resident_id']!=int(current_user.id) or m['kind']!='complaint'): abort(403)
    # Reuse the authorized file metadata instead of querying GridFS twice.
    stream = io.BytesIO(GridOut(mongo['fs'], file_document=f).read())
    download = request.args.get('download') == '1'
    if m['kind'] == 'photo' and not download and request.args.get('size') == 'avatar':
        with Image.open(stream) as image:
            image.thumbnail((96, 96))
            stream = io.BytesIO()
            image.convert('RGB').save(stream, 'JPEG', quality=80)
            stream.seek(0)
        return send_file(stream, mimetype='image/jpeg')
    return send_file(stream,mimetype=m['mime'],download_name=f['filename'],as_attachment=download)

def pdf_response(buf,c,filename):
    c.showPage(); c.save(); buf.seek(0); return send_file(buf,mimetype='application/pdf',download_name=filename,as_attachment=True)

@app.get('/receipt/<int:id>')
@manager_only
def receipt(id):
    p=one('SELECT p.*,b.month,b.resident_id,r.name FROM payments p JOIN bills b ON b.id=p.bill_id JOIN residents r ON r.id=b.resident_id WHERE p.id=%s',(id,))
    if not p: abort(404)
    buf=io.BytesIO(); c=canvas.Canvas(buf,pagesize=(420,300)); c.setFont('Helvetica-Bold',19); c.drawString(25,260,'SMART PG | Rent receipt'); c.setFont('Helvetica',12)
    for i,v in enumerate([f'Receipt: PG-R-{id}',f'Resident: {p["name"]}',f'Billing month: {p["month"]:%Y-%m}',f'Amount: INR {p["amount"]:.2f}',f'Method: {p["method"]}',f'Paid: {p["paid_at"]}']): c.drawString(25,225-i*25,v[:65])
    return pdf_response(buf,c,f'receipt-{id}.pdf')

@app.get('/id-card/<int:rid>')
@manager_only
def idcard(rid):
    r=one(ACTIVE_SQL+' WHERE r.id=%s AND r.active=1',(rid,))
    if not r: abort(404)
    buf=io.BytesIO(); c=canvas.Canvas(buf,pagesize=(340,210)); c.setFillColorRGB(.04,.29,.21); c.rect(0,160,340,50,fill=1,stroke=0); c.setFillColorRGB(1,1,1); c.setFont('Helvetica-Bold',16); c.drawString(15,180,'SMART PG | RESIDENT ID'); c.setFillColorRGB(.08,.15,.12)
    f=latest_photo(rid)
    if f: c.drawImage(ImageReader(io.BytesIO(files.get(ObjectId(f)).read())),15,53,75,95,preserveAspectRatio=True,anchor='c')
    else: c.rect(15,53,75,95); c.setFont('Helvetica',9); c.drawString(22,95,'No photo')
    c.setFont('Helvetica-Bold',12); c.drawString(100,137,r['name'][:32]); c.setFont('Helvetica',10)
    for i,v in enumerate([f'PG-{rid:05}',f'Room: {r["room"]} / {r["bed"]}',f'Joined: {r["joining"]}']): c.drawString(100,116-i*17,v)
    qr=qrcode.make(url_for('verify_id',rid=rid,_external=True)).convert('RGB'); c.drawImage(ImageReader(qr),248,12,78,78); c.drawString(15,24,'Scan for manager verification')
    return pdf_response(buf,c,f'PG-{rid:05}-id.pdf')

@app.get('/verify/<int:rid>')
@manager_only
def verify_id(rid):
    r=one(ACTIVE_SQL+' WHERE r.id=%s',(rid,)); return render_template('verify.html',r=r)

@app.errorhandler(403)
def forbidden(e): return render_template('error.html',message='You do not have permission to view this record.'),403
@app.errorhandler(413)
def too_large(e): return render_template('error.html',message='Upload is too large. Maximum file size is 8 MB; total request 12 MB.'),413

if __name__=='__main__':
    import time
    require_manager_hash()
    for attempt in range(12):
        try:
            init(); break
        except Exception:
            if attempt == 11: raise
            app.logger.warning('Waiting for database readiness...'); time.sleep(3)
    app.run(host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','5000')),debug=False)


