"""Run only on a disposable/demo database: creates synthetic records, leaves history intact.
Usage from project root: python -m tests.smoke
Docker: docker compose exec web python -m tests.smoke
"""
import io, os, re, uuid
from datetime import date, timedelta
from PIL import Image
from app import app, init
from manager_auth import MANAGER_USERNAME
from werkzeug.security import check_password_hash
from db import one, query, mongo, sql


def run():
    init(); app.testing=True
    c=app.test_client(); suffix=uuid.uuid4().hex[:6]; today=date.today().isoformat(); month=today[:7]
    def token(client,path='/'):
        response=client.get(path); assert response.status_code==200,(path,response.status_code)
        with client.session_transaction() as s: return s['csrf']
    def action(name,data,path='/',client=c):
        response=client.post('/action/'+name,data={'csrf':token(client,path),**data},follow_redirects=True)
        assert response.status_code==200,(name,response.status_code)
        assert b'class="flash error"' not in response.data,(name,response.data[:1000]); return response
    # Explicit test password; the live app never reads this test variable.
    owner_password=os.environ['PG_TEST_MANAGER_PASSWORD']
    def manager_login(client, username, password):
        return client.post('/login',data={'csrf':token(client,'/login'),'role':'manager','email':username,'password':password})
    assert manager_login(c,'manager',owner_password).status_code==200
    assert manager_login(c,'manager_demo',owner_password).status_code==200
    if os.getenv('MANAGER_PASSWORD') and os.getenv('MANAGER_PASSWORD')!=owner_password:
        assert manager_login(c,MANAGER_USERNAME,os.getenv('MANAGER_PASSWORD')).status_code==200
        assert manager_login(c,os.getenv('MANAGER_USERNAME','manager'),os.getenv('MANAGER_PASSWORD')).status_code==200
    assert manager_login(c,MANAGER_USERNAME,'wrong').status_code==200
    assert manager_login(c,MANAGER_USERNAME,owner_password).status_code==302
    assert c.get('/').status_code==200
    room='T'+suffix.upper(); action('room_add',{'number':room,'capacity':'2','rent':'5500'})
    beds=query('SELECT b.id FROM beds b JOIN rooms r ON r.id=b.room_id WHERE r.number=%s ORDER BY b.id',(room,)); assert len(beds)==2
    email=f'demo-{suffix}@example.test'; image=io.BytesIO(); Image.new('RGB',(120,160),'#9fc9b1').save(image,'JPEG'); image.seek(0)
    action('resident_add',{'name':'Demo Resident '+suffix,'age':'21','gender':'Male','phone':'9000000000','email':email,'password':'DemoPass123','confirm_password':'DemoPass123','joining':today,'bed_id':str(beds[0]['id']),'organization':'Demo College','photo':(image,'photo.jpg')})
    r=one('SELECT id FROM residents WHERE email=%s',(email,)); rid=r['id']; profile=f'/residents/{rid}'; assert mongo.profiles.find_one({'resident_id':rid})
    assert mongo['fs.files'].find_one({'metadata.resident_id':rid,'metadata.kind':'photo'})
    # Same bed is rejected without dropping the resident's current assignment.
    bad=c.post('/action/transfer',data={'csrf':token(c,profile),'rid':rid,'bed_id':beds[0]['id']},follow_redirects=True); assert b'class="flash error"' in bad.data
    action('transfer',{'rid':rid,'bed_id':beds[1]['id']},profile)
    assert one('SELECT bed_id FROM assignments WHERE resident_id=%s AND end_date IS NULL',(rid,))['bed_id']==beds[1]['id']
    im=io.BytesIO(); Image.new('RGB',(80,80),'white').save(im,'PNG'); im.seek(0)
    action('document_add',{'rid':rid,'category':'Other','file':(im,'demo.png')},profile); doc=mongo['fs.files'].find_one({'metadata.resident_id':rid,'metadata.kind':'document'}); fid=str(doc['_id'])
    action('document_verify',{'rid':rid,'file_id':fid,'verified':'yes'},profile); assert mongo['fs.files'].find_one({'_id':doc['_id']})['metadata']['verified']
    assert c.get('/file/'+fid).status_code==200
    action('bill_add',{'rid':rid,'month':month,'amount':'5500'})
    bill=one('SELECT id FROM bills WHERE resident_id=%s',(rid,)); action('payment',{'bill_id':bill['id'],'amount':'2500','method':'UPI'})
    p=one('SELECT id FROM payments WHERE bill_id=%s',(bill['id'],)); assert c.get('/receipt/'+str(p['id'])).data.startswith(b'%PDF')
    action('deposit',{'rid':rid,'amount':'1000','kind':'Received','method':'Cash'})
    action('visitor_add',{'rid':rid,'name':'Demo Visitor','phone':'9000000001','purpose':'Demo visit'})
    v=one('SELECT id FROM visitors WHERE resident_id=%s',(rid,)); action('visitor_exit',{'id':v['id']})
    action('leave_add',{'rid':rid,'start':today,'expected':(date.today()+timedelta(days=2)).isoformat(),'reason':'Demo trip'})
    def headcount():
        return int(re.search(rb'Food headcount</small><strong>(\d+)',c.get('/').data)[1])
    away=headcount()
    l=one('SELECT id FROM leaves WHERE resident_id=%s',(rid,)); action('leave_return',{'id':l['id'],'actual':today})
    resident=app.test_client(); resident.post('/login',data={'csrf':token(resident,'/login'),'role':'resident','email':email,'password':'DemoPass123'},follow_redirects=True)
    assert headcount()==away+1
    assert one('SELECT exit_at FROM visitors WHERE id=%s',(v['id'],))['exit_at']
    assert resident.get('/file/'+fid).status_code==403; assert resident.get('/rent').status_code==403
    evidence=io.BytesIO()
    Image.new('RGB',(80,80),'blue').save(evidence,'PNG')
    evidence.seek(0)
    action('complaint_add',{'category':'Water','priority':'High','description':'Demo issue '+suffix,'evidence':(evidence,'water.png')},'/portal',resident)
    issue=mongo.complaints.find_one({'resident_id':rid})
    photo='/file/'+str(issue['evidence'])
    assert ('Demo issue '+suffix).encode() in c.get('/complaints').data
    assert c.get(photo).mimetype.startswith('image/') and resident.get(photo).status_code==200
    action('complaint_update',dict(id=str(issue['_id']),status='In progress',remarks='Checking tap'))
    assert b'Checking tap' in resident.get('/portal').data
    complaint=mongo.complaints.find_one({'resident_id':rid}); action('complaint_update',{'id':str(complaint['_id']),'status':'Resolved','remarks':'Demo resolved'})
    comment='Demo feedback '+suffix
    action('feedback_add',{'comment':comment,**{'score_'+str(i):str(v) for i,v in enumerate([1,2,3,4,5,4])}},'/portal/feedback',resident)
    review=c.get('/feedback').get_data(as_text=True)
    assert comment in review and 'Demo Resident '+suffix in review
    for score in ('Food 1/5','Cleanliness 2/5','Water 3/5','Wi-Fi 4/5','Maintenance 5/5','Overall 4/5'):
        assert score in review,score
    assert b'Feedback submitted' in c.get('/activity').data
    if mongo.feedback.count_documents({})==1:
        dashboard=c.get('/').get_data(as_text=True)
        assert '4.0/5' in dashboard and 'Food: 1.0' in dashboard
        assert '₹2,500.00' in dashboard and '₹3,000.00' in dashboard
    assert mongo.feedback.find_one({'resident_id':rid}); assert resident.get('/id-card/'+str(rid)).status_code==403
    assert c.get('/id-card/'+str(rid)).data.startswith(b'%PDF')
    assert resident.get('/receipt/'+str(p['id'])).status_code==403
    assert b'Demo resolved' in resident.get('/portal').data
    assert b'Demo feedback' in resident.get('/portal/feedback').data
    for path in ('/rooms','/residents',profile,'/rent','/complaints','/feedback','/activity','/visitors','/leave'):
        assert resident.get(path).status_code==403, path
    for action_name in ('feedback_add','complaint_add'):
        assert c.post('/action/'+action_name,data={'csrf':token(c)}).status_code==403
    for action_name in ('room_add','payment','complaint_update','moveout'):
        assert resident.post('/action/'+action_name,data={'csrf':token(resident,'/portal')}).status_code==403
    assert c.get('/verify/'+str(rid)).status_code==200
    action('document_delete',{'rid':rid,'file_id':fid},profile); assert not mongo['fs.files'].find_one({'_id':doc['_id']})
    for path in ('/','/rooms','/residents',profile,'/rent','/complaints','/feedback','/activity','/visitors','/leave'): assert c.get(path).status_code==200,path
    assert mongo.activity.count_documents({'resident_id':rid})>=10
    print('PASS: hybrid writes, transfer, duplicate bed rejection, GridFS verification and authorization, payments/PDF, visitor, leave, complaint, feedback, ID and all manager views.')
    def reject(action_name,**fields):
        result=c.post('/action/'+action_name,data=dict(csrf=token(c),**fields),follow_redirects=True)
        assert b'class="flash error"' in result.data,action_name
    reject('payment',bill_id=bill['id'],amount='3001',method='Cash')
    reject('deposit',rid=rid,amount='1001',kind='Refunded',method='Cash')
    action('deposit',dict(rid=rid,amount='500',kind='Refunded',method='Cash'))
    assert len(query('SELECT id FROM deposits WHERE resident_id=%s',(rid,)))==2
    room_id=one('SELECT id FROM rooms WHERE number=%s',(room,))['id']
    marker=('Demo issue '+suffix).encode()
    assert marker in c.get(f'/complaints?room={room_id}&category=Water&status=Resolved').data
    assert marker not in c.get('/complaints?status=Pending').data
    edit=dict(id=room_id,number=room,rent='5500',capacity='3',status='Active')
    reject('room_edit',**dict(edit,status='Maintenance'))
    for capacity in (3,4):
        action('room_edit',dict(edit,capacity=capacity))
        assert len(query('SELECT id FROM beds WHERE room_id=%s',(room_id,)))==capacity
    other='second-'+email
    fields=dict(name='Second Test',age='22',gender='Female',phone='9000000002',email=other,password='OtherPass123',confirm_password='OtherPass123',joining=today,bed_id=beds[0]['id'])
    reject('resident_add',**dict(fields,confirm_password='Mismatch123'))
    assert not one('SELECT id FROM residents WHERE email=%s',(other,))
    action('resident_add',fields)
    second=app.test_client()
    def login(client,address,pw):
        return client.post('/login',data=dict(csrf=token(client,'/login'),role='resident',email=address,password=pw))
    assert login(second,other,'wrong').status_code==200
    assert login(second,other,fields['password']).status_code==302
    assert second.get(photo).status_code==403
    assert comment.encode() not in second.get('/portal/feedback').data
    assert ('Demo issue '+suffix).encode() not in second.get('/portal').data
    for _ in range(2): action('bill_batch',dict(month=month))
    assert len(query('SELECT id FROM bills WHERE resident_id IN (SELECT id FROM residents WHERE email IN (%s,%s)) AND month=%s',(email,other,month+'-01')))==2
    action('photo_delete',dict(rid=rid,file_id=str(mongo['fs.files'].find_one({'metadata.resident_id':rid,'metadata.kind':'photo'})['_id'])))
    action('moveout',dict(rid=rid))
    assert resident.get('/portal').status_code==302
    assert login(app.test_client(),email,'DemoPass123').status_code==200
    # Legacy account without a usable password, including a moved-out resident.
    with sql(True) as cur:
        cur.execute("UPDATE residents SET password_hash='' WHERE id=%s",(rid,))
    action('resident_password',dict(rid=rid,password='ReadmitPass123',confirm_password='ReadmitPass123'),profile)
    assert login(app.test_client(),email,'ReadmitPass123').status_code==200
    action('reactivate',dict(rid=rid,bed_id=beds[1]['id']))
    assert login(app.test_client(),email,'DemoPass123').status_code==200
    assert login(app.test_client(),email,'ReadmitPass123').status_code==302
    second_id=one('SELECT id FROM residents WHERE email=%s',(other,))['id']
    action('resident_edit',dict(fields,rid=second_id,name='Updated Test'))
    password_path=f'/residents/{second_id}'
    assert b'Set / reset password' in c.get(password_path).data
    original=one('SELECT password_hash FROM residents WHERE id=%s',(second_id,))['password_hash']
    assert check_password_hash(original,fields['password'])
    reject('resident_password',rid=second_id,password='ChangedPass123',confirm_password='Mismatch123')
    reject('resident_password',rid=second_id,password='short',confirm_password='short')
    assert one('SELECT password_hash FROM residents WHERE id=%s',(second_id,))['password_hash']==original
    assert second.post('/action/resident_password',data=dict(csrf=token(second,'/portal'),rid=second_id,password='ChangedPass123',confirm_password='ChangedPass123')).status_code==403
    action('resident_password',dict(rid=second_id,password='ChangedPass123',confirm_password='ChangedPass123'),password_path)
    new=one('SELECT password_hash FROM residents WHERE id=%s',(second_id,))['password_hash']
    assert new!=original and check_password_hash(new,'ChangedPass123')
    assert second.get('/portal').status_code==302
    assert login(second,other,fields['password']).status_code==200
    assert login(second,other,'ChangedPass123').status_code==302
    assert b'Updated Test' in second.get('/portal').data
    assert b'Login password reset for Updated Test' in c.get('/activity').data
    assert b'ChangedPass123' not in c.get('/activity').data
    replacement=io.BytesIO()
    Image.new('RGB',(80,80),'green').save(replacement,'PNG')
    replacement.seek(0)
    action('photo',dict(rid=rid,file=(replacement,'new.png')))
    assert mongo['fs.files'].count_documents({'metadata.resident_id':rid,'metadata.kind':'photo'})==1
    action('room_add',dict(number='X'+room,capacity=4,rent=5000))
    extra=one('SELECT id FROM rooms WHERE number=%s',('X'+room,))['id']
    for status in ('Maintenance','Archived'):
        action('room_edit',dict(edit,id=extra,number='X'+room,status=status))
        assert one('SELECT status FROM rooms WHERE id=%s',(extra,))['status']==status
    print('PASS: manager ratings, dashboard, evidence, replies, privacy, capacity, refunds, batch billing, move-out and reactivation')

if __name__=='__main__': run()
