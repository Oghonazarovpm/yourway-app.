"""Same-origin API. Never serve project root or config.json."""
import argparse
import asyncio
import base64
import csv
from datetime import date as calendar_date
import hashlib
import hmac
import secrets
import shutil
import io
import json
import math
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlparse
from aiohttp import web
from aiogram.utils.web_app import safe_parse_webapp_init_data
import ai as ai_mod
import demo_examples
import revision_api
from types import SimpleNamespace
import demo_workspaces
from service import Service, digest

ROOT=Path(__file__).resolve().parent
HOME=Path(os.environ.get('YOURWAY_HOME') or ROOT)  # config.json and data/ may live apart from the code (release folder)


def fail(message,status=400):
    raise APIError(message,status)


class APIError(Exception):
    def __init__(self,message,status=400):
        self.message,self.status=message,status


def text(data,key,limit=500,required=True):
    v=data.get(key,'')
    if not isinstance(v,str) or len(v)>limit or (required and not v.strip()):
        fail('Проверьте поле '+key)
    return v.strip()


def num(data,key,low,high,integer=False):
    try:
        raw=data[key]
        if isinstance(raw,bool): raise ValueError()
        v=float(raw)
        if not math.isfinite(v) or not low<=v<=high or (integer and v!=int(v)):raise ValueError()
        return int(v) if integer else v
    except (KeyError,ValueError,TypeError):fail('Проверьте поле '+key)


def safe_url(value):
    if value and (urlparse(value).scheme!='https' or not urlparse(value).netloc):
        fail('Ссылка должна начинаться с https://')
    return value


def create_app(db_path=None,config=None,demo=False,public_demo=False):
    config=dict(config or {})
    if public_demo:  # visitors' files: small by default, so one workspace cannot be filled by a single upload
        for k,v in (('video_max_mb',25),('lesson_video_max_mb',30),('video_retention_days',1)):config.setdefault(k,v)
    if public_demo and (not demo or not config.get("public_url", "").startswith("https://")):
        raise ValueError("Public demo needs a fixed HTTPS origin and isolated demo mode")
    ws=None
    if public_demo:
        # Each visitor works in an own workspace (own DB and files); `db` resolves to it per request. See demo_workspaces.py.
        ws=demo_workspaces.Workspaces(Path(db_path or HOME/'data'/'public-demo'/'x').parent/'workspaces',seed=lambda w:seed_workspace(w),
                                      max_live=int(config.get('demo_workspaces_max',100)),per_ip_hour=int(config.get('demo_workspaces_per_ip_hour',10)))
        ws.workspace_cap=float(config.get('demo_workspace_cap_mb',60))*1024**2
        ws.total_cap=float(config.get('demo_total_cap_mb',3000))*1024**2
        db=demo_workspaces.CurrentDB()
    else:
        db=Service(db_path or HOME/'data'/'fitness.sqlite3')
        if demo:db.seed_demo()

    def data_dir():
        if ws:return demo_workspaces.CURRENT.get().folder
        return Path(db_path).parent if db_path else HOME/'data'
    def video_dir():return data_dir()/'uploads'/'video'
    def lesson_dir():return data_dir()/'uploads'/'lessons'
    admins=set(config.get('admin_ids',[]))

    def role(uid):
        if uid in admins:return 'admin'
        r=db.rows('SELECT role FROM staff WHERE uid=?',(uid,))
        return r[0]['role'] if r else 'member'

    def allowed(actor,target,medical=False):
        r=role(actor)
        if actor==target:return True
        if medical and not db.consent(target,'medical'):return False  # doctor sees medical data only with this consent
        if r=='admin':return not medical
        if medical and r!='doctor':return False
        return bool(r in ('trainer','doctor') and db.rows('SELECT 1 FROM assignments WHERE staff_id=? AND uid=?',(actor,target)))

    def require_staff(req,admin=False):
        # Partners are not project staff: no access to members, materials or documents.
        if req['role'] not in ('admin','trainer','doctor') or (admin and req['role']!='admin'):fail('Недостаточно прав',403)

    @web.middleware
    async def guard(req,handler):
        try:
            if demo and not public_demo and (req.remote not in ('127.0.0.1','::1') or req.host.split(':')[0] not in ('localhost','127.0.0.1')):
                fail('Локальный режим недоступен извне',403)
            if req.path.startswith('/api/'):
                if req.method not in ('GET','HEAD') and req.headers.get('Origin'):
                    expected=config.get('public_url','').rstrip('/') or f'{req.scheme}://{req.host}'
                    if req.headers['Origin']!=expected:fail('Недопустимый источник запроса',403)
                if req.path not in ('/api/login','/api/bootstrap'):
                    token=req.headers.get('Authorization','').removeprefix('Bearer ')
                    rows=db.rows('SELECT uid FROM sessions WHERE hash=? AND expires>?',(digest(token),time.time()))
                    if not rows:fail('Войдите через Telegram',401)
                    req['uid']=rows[0]['uid'];req['role']=role(req['uid'])
            response=await handler(req)
        except APIError as e:response=web.json_response({'error':e.message},status=e.status)
        except (json.JSONDecodeError,UnicodeDecodeError):response=web.json_response({'error':'Некорректные данные'},status=400)
        except web.HTTPException as e:response=e
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors https://web.telegram.org https://*.telegram.org; base-uri 'none'; form-action 'self'"
        response.headers['Cache-Control']='no-store'
        return response

    @web.middleware
    async def workspace(req,handler):
        """Public demo: binds the request to the visitor's own workspace found by the secret cookie.
        Only a login creates a workspace; any other API or media request without a valid secret is refused."""
        w=ws.get(req.cookies.get(demo_workspaces.COOKIE));new=None
        if w is None:
            if req.path=='/api/login' and req.method=='POST':
                if req.headers.get('Origin')!=config.get('public_url','').rstrip('/'):
                    return web.json_response({'error':'Недопустимый источник запроса'},status=403)
                try:new,w=ws.create(client_ip(req))
                except demo_workspaces.LimitError as e:return web.json_response({'error':e.message},status=e.status)
            elif (req.path.startswith('/api/') and req.path!='/api/bootstrap') or req.path.startswith('/media/'):
                return web.json_response({'error':'Демо-сессия закончилась. Обновите страницу, чтобы начать заново.'},status=401)
        token=demo_workspaces.CURRENT.set(w)
        try:response=await handler(req)
        finally:demo_workspaces.CURRENT.reset(token)
        if new:response.set_cookie(demo_workspaces.COOKIE,new,max_age=int(ws.ttl),path='/',httponly=True,samesite='Strict',
                                   secure=bool(config.get('cookie_secure',True)))
        return response

    app=web.Application(middlewares=[workspace,guard] if ws else [guard],client_max_size=8*1024**2)
    app['db']=db;app['workspaces']=ws

    async def body(req):
        v=await req.json()
        if not isinstance(v,dict):fail('Ожидается объект')
        return v

    def user_view(uid):
        u=dict(db.user(uid));u.pop('state',None)
        a=db.rows('SELECT * FROM account WHERE uid=?',(uid,))
        u['account']=dict(a[0]) if a else {'consent':None,'height':None,'consultations':0}
        u['active']=db.active(uid);u['day']=db.day(uid);u['role']=role(uid)
        u['consents']={r['kind']:{'granted':r['granted'],'revoked':r['revoked'],'version':r['version']}
                       for r in db.rows('SELECT kind,granted,revoked,version FROM consents WHERE uid=?',(uid,))}
        u['program_ready']=db.program_ready(uid);u['free_consultations']=db.free_consultations(uid)
        u['in_grace']=db.in_grace(uid);u['grace_until']=u['until']+db.grace_days()*86400 if u['until'] else 0
        s=db.rows('SELECT id,title,program,starts FROM streams WHERE id=?',(u['stream_id'],)) if u['stream_id'] else []
        u['stream']=dict(s[0]) if s else None
        return u

    REACTIONS=('plan','rhythm','will')
    FORMATS={'online':'Видеозвонок','offline':'Очно'}

    def local_time(stamp):
        # Project timezone: Dushanbe, UTC+5, no daylight saving.
        return time.strftime('%d.%m в %H:%M',time.gmtime(stamp+5*3600))

    def member_slots(uid,now):
        return [dict(r) for r in db.rows('''SELECT s.id,s.starts,s.minutes,s.doctor,u.name doctor_name FROM slots s
            JOIN assignments a ON a.staff_id=s.doctor AND a.uid=? JOIN staff st ON st.uid=s.doctor AND st.role='doctor'
            LEFT JOIN users u ON u.id=s.doctor
            WHERE s.removed=0 AND s.starts>? AND NOT EXISTS(SELECT 1 FROM bookings b WHERE b.slot_id=s.id AND b.status='booked')
            ORDER BY s.starts LIMIT 60''',(uid,now+3600))]

    def notify_doctor(slot_id,message,key):
        r=db.rows('SELECT doctor FROM slots WHERE id=?',(slot_id,))
        if r:db.enqueue(r[0]['doctor'],time.time(),message,key)

    def booking_job(bid,uid,starts,fmt):
        db.run("UPDATE jobs SET status='cancelled' WHERE key LIKE ? AND status='pending'",(f'booking:{bid}:%',))
        if starts:
            db.enqueue(uid,max(time.time(),starts-86400),f'Напоминание: консультация врача {local_time(starts)} (время Душанбе), формат — {FORMATS[fmt].lower()}.',f'booking:{bid}:{int(starts)}')

    async def bootstrap(req):
        return web.json_response({'demo':demo,'public_demo':public_demo,'bot_username':config.get('bot_username','v_svoem_tempe_fit_bot'),
                                  'payment_instructions':config.get('payment_instructions','Демонстрация: не переводите деньги.' if demo else ''),
                                  'privacy':config.get('privacy_text',''),'medical_consent_text':config.get('medical_consent_text',''), 'ready':bool(config.get('privacy_text')) or demo,
                                  'video_max_mb':VIDEO_MAX//1024**2,'video_retention_days':RETENTION})

    attempts={}
    def client_ip(req):
        """Behind a local HTTPS proxy every request comes from 127.0.0.1; with trust_proxy the proxy-appended
        (rightmost) X-Forwarded-For address is used so the login limit applies per visitor, not to everyone."""
        if config.get('trust_proxy') and req.remote in ('127.0.0.1','::1'):
            forwarded=req.headers.get('X-Forwarded-For','').split(',')[-1].strip()
            if forwarded:return forwarded[:64]
        return req.remote

    async def login(req):
        now=time.time();ip=client_ip(req)
        if len(attempts)>5000:  # drop idle addresses so the table cannot grow without bound
            for k in [k for k,v in attempts.items() if not v or now-v[-1]>60]:del attempts[k]
        attempts[ip]=[t for t in attempts.get(ip,[]) if now-t<60]
        data=await body(req);uid=None
        if not (demo and data.get('demo')):  # switching demo roles is not guessing anything; new demo spaces are limited separately
            if len(attempts[ip])>=15:fail('Слишком много попыток. Подождите минуту.',429)
            attempts[ip].append(now)
        if demo and data.get('demo') in ('member','newcomer','admin','trainer','doctor','partner'):
            uid={'member':1001,'newcomer':1003,'admin':9001,'trainer':9002,'doctor':9003,'partner':9004}[data['demo']]
        elif data.get('init_data'):
            try:
                auth=safe_parse_webapp_init_data(config['token'],text(data,'init_data',12000))
                age=time.time()-auth.auth_date.timestamp()
                if not auth.user or not -30<=age<=3600:raise ValueError()
                uid=auth.user.id
                db.register(uid,auth.user.first_name)
                if auth.start_param:db.attribute(uid,auth.start_param,'mini_app')
            except (ValueError,KeyError):fail('Срок входа истёк. Откройте приложение заново из Telegram.',401)
        elif data.get('code'):
            uid=db.redeem(text(data,'code',100))
        if not uid:fail('Неверный или просроченный код',401)
        return web.json_response({'token':db.session(uid)})

    async def me(req):
        uid=req['uid'];u=user_view(uid)
        all_mats=db.rows('SELECT * FROM materials WHERE program=? AND published=1 ORDER BY day,id',(u['program'],))
        materials=[]
        done={r['material_id']:r['created'] for r in db.rows('SELECT material_id,created FROM finished WHERE uid=?',(uid,))}
        reacted={r['material_id']:r['reaction'] for r in db.rows('SELECT material_id,reaction FROM reactions WHERE uid=?',(uid,))}
        for row in all_mats:
            m=dict(row);m['locked']=not u['active'] or not u['program_ready'] or m['day']>u['day'];m['done']=m['id'] in done
            m['done_at']=done.get(m['id']);m['reaction']=reacted.get(m['id'])
            if m['locked']:m['body']='';m['url']=''
            m['has_video']=bool(m.pop('video_file',None));m.pop('video_mime',None);m.pop('video_size',None)
            w=db.watch_summary(uid,m['id'],m['video_duration']) if m['has_video'] and not m['locked'] else None
            m['watch']={'percent':w['percent'],'last_position':w['last_position'],'completed':w['completed']} if w else None
            materials.append(m)
        return web.json_response({'user':u,'materials':materials,
            'measurements':[dict(r) for r in db.rows('SELECT * FROM measurements WHERE uid=? ORDER BY created,id',(uid,))],
            'checkins':[dict(r) for r in db.rows('SELECT * FROM checkins WHERE uid=? ORDER BY created DESC LIMIT 12',(uid,))],
            # Common events for everyone plus events of the member's own stream; links only with active access.
            'events':[{**dict(r),'url':r['url'] if u['active'] else ''} for r in db.rows('SELECT id,title,starts,url,stream_id FROM events WHERE starts>? AND (stream_id IS NULL OR stream_id=?) ORDER BY starts LIMIT 20',(time.time()-3*3600,u['stream_id'] or -1))],
            'offers':[dict(r) for r in db.rows('SELECT * FROM offers WHERE active=1 ORDER BY id')],
            'orders':[dict(r) for r in db.rows('SELECT id,title,kind,amount,currency,status,created,note FROM orders WHERE uid=? ORDER BY id DESC LIMIT 100',(uid,))],
            'food':[dict(r) for r in db.rows('SELECT * FROM food_entries WHERE uid=? ORDER BY day DESC,id DESC LIMIT 500',(uid,))],
            'activity':[dict(r) for r in db.rows('SELECT day,steps FROM activity WHERE uid=? ORDER BY day DESC LIMIT 90',(uid,))],
            'documents':[dict(r) for r in db.rows('SELECT id,title,created FROM documents WHERE uid=? ORDER BY id DESC',(uid,))],
            'bookings':[dict(r) for r in db.rows('''SELECT b.id,b.format,b.status,s.starts,s.minutes,u.name doctor_name FROM bookings b
                JOIN slots s ON s.id=b.slot_id LEFT JOIN users u ON u.id=s.doctor WHERE b.uid=? ORDER BY s.starts DESC LIMIT 30''',(uid,))],
            'slots':member_slots(uid,time.time()),
            'videos':[dict(r) for r in db.rows('SELECT v.id,v.material_id,m.title material,v.note,v.size,v.created,v.status,v.feedback,v.reviewed,v.deleted FROM video_reports v LEFT JOIN materials m ON m.id=v.material_id WHERE v.uid=? ORDER BY v.id DESC LIMIT 50',(uid,))],
            'has_trainer':bool(trainers_of(uid)),
            'community':community_view(uid,u),
            'questions':[question_view(q) for q in db.rows('SELECT id,form,kind,label,help,options,required,min,max FROM questions WHERE active=1 ORDER BY form,position,id')],
            'answers':{str(a['question_id']):json.loads(a['value']) for a in db.rows('SELECT question_id,value FROM answers WHERE uid=? AND checkin_id IS NULL',(uid,))},
            'program_assignment':db.setting('program_assignment','auto'),**app['me_extra'](uid,u)})

    async def offers(req):
        require_staff(req,True);d=await body(req)
        kind=text(d,'kind',30)
        if kind not in ('subscription','consultation','service'):fail('Неверный тип тарифа')
        currency=text(d,'currency',3).upper()
        if currency not in ('TJS','RUB','USD'):fail('Выберите TJS, RUB или USD')
        values=(text(d,'title',100),kind,num(d,'amount',1,100000000,True),currency,
                num(d,'days',1,366,True) if kind=='subscription' else 0,
                num(d,'consultations',1,100,True) if kind=='consultation' else 0,
                int(d.get('active') is True))
        if d.get('id'):
            oid=num(d,'id',1,10**12,True)
            if not db.rows('SELECT 1 FROM offers WHERE id=?',(oid,)):fail('Тариф не найден',404)
            db.run('UPDATE offers SET title=?,kind=?,amount=?,currency=?,days=?,consultations=?,active=? WHERE id=?',(*values,oid))
        else:
            db.run('INSERT INTO offers(title,kind,amount,currency,days,consultations,active) VALUES(?,?,?,?,?,?,?)',values)
        return web.json_response({'ok':True})

    async def order_create(req):
        d=await body(req);uid=req['uid'];require_consent(uid)
        if not demo and not config.get('payment_instructions'):fail('Оплата пока не настроена организатором',409)
        oid=num(d,'offer_id',1,10**12,True)
        found=db.rows('SELECT * FROM offers WHERE id=? AND active=1',(oid,))
        if not found:fail('Тариф недоступен',404)
        offer=dict(found[0])
        existing=db.rows("SELECT id FROM orders WHERE uid=? AND offer_id=? AND status IN ('draft','pending','rejected') ORDER BY id DESC LIMIT 1",(uid,oid))
        if existing:return web.json_response({'id':existing[0]['id']})
        cur=db.run('INSERT INTO orders(uid,offer_id,title,kind,amount,currency,days,consultations,created) VALUES(?,?,?,?,?,?,?,?,?)',
                   (uid,oid,offer['title'],offer['kind'],offer['amount'],offer['currency'],offer['days'],offer['consultations'],time.time()))
        return web.json_response({'id':cur.lastrowid})

    async def receipt_upload(req):
        d=await body(req);oid=num(d,'id',1,10**12,True)
        rows=db.rows('SELECT * FROM orders WHERE id=? AND uid=?',(oid,req['uid']))
        if not rows:fail('Заявка не найдена',404)
        if rows[0]['status'] not in ('draft','rejected'):fail('Чек уже отправлен на проверку',409)
        try:content=base64.b64decode(text(d,'content',7*1024**2),validate=True)
        except ValueError:fail('Неверный файл')
        if len(content)>5*1024**2:fail('Файл должен быть не больше 5 МБ')
        mime='application/pdf' if content.startswith(b'%PDF-') else 'image/png' if content.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if content.startswith(b'\xff\xd8\xff') else None
        if not mime:fail('Нужен файл PDF, PNG или JPEG')
        # No await from here to the commit: the check, the write and the accounting happen as one step.
        res=Reservation();delta=len(content)-len(rows[0]['receipt'] or b'')  # a replaced receipt gives its bytes back
        res.take(max(delta,0))
        try:db.run("UPDATE orders SET receipt=?,receipt_type=?,status='pending',note='' WHERE id=?",(content,mime,oid))
        except BaseException:res.release();raise
        res.commit(delta)
        db.log(req['uid'],'receipt_submitted',oid)
        return web.json_response({'ok':True})

    async def receipt_download(req):
        rows=db.rows('SELECT uid,receipt,receipt_type FROM orders WHERE id=?',(int(req.match_info['id']),))
        if not rows or (rows[0]['uid']!=req['uid'] and req['role']!='admin'):fail('Чек недоступен',403)
        row=rows[0]
        if not row['receipt']:fail('Чек ещё не загружен',404)
        ext={'application/pdf':'pdf','image/png':'png','image/jpeg':'jpg'}[row['receipt_type']]
        return web.Response(body=row['receipt'],content_type=row['receipt_type'],headers={'Content-Disposition':'attachment; filename="receipt.'+ext+'"'})

    async def order_queue(req):
        require_staff(req,True)
        return web.json_response({'orders':[dict(r) for r in db.rows('SELECT o.id,o.uid,u.name,o.title,o.amount,o.currency,o.status,o.note,o.created FROM orders o JOIN users u ON u.id=o.uid ORDER BY o.id DESC LIMIT 500')],
                                  'offers':[dict(r) for r in db.rows('SELECT * FROM offers ORDER BY id')]})

    async def order_decide(req):
        require_staff(req,True);d=await body(req);oid=num(d,'id',1,10**12,True);action=text(d,'action',20)
        if action not in ('approve','reject'):fail('Неверное действие')
        note=text(d,'note',500) if action=='reject' else ''
        # A single transaction covers status and entitlement; repeated approval cannot grant twice.
        with db.db:
            row=db.db.execute('SELECT * FROM orders WHERE id=?',(oid,)).fetchone()
            if not row:fail('Заявка не найдена',404)
            if row['status']=='approved' and action=='approve':return web.json_response({'ok':True})
            if row['status']!='pending':fail('Заявка не ожидает проверки',409)
            now=time.time()
            if action=='approve':
                if row['kind']=='subscription':
                    user=db.user(row['uid']);first_access=not user['until']
                    # Active or in grace: continue from the paid end date (grace days are not free). Otherwise from today.
                    db.db.execute('UPDATE users SET until=?,started=? WHERE id=?',
                                  (db.renewal_base(user,now)+row['days']*86400,user['started'] or now,row['uid']))
                else:
                    db.db.execute('INSERT INTO account(uid,consultations) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET consultations=account.consultations+excluded.consultations',
                                  (row['uid'],row['consultations']))
                db.accrue_commission(row,now)
            db.db.execute('UPDATE orders SET status=?,note=?,reviewer=?,decided=? WHERE id=?',
                          ('approved' if action=='approve' else 'rejected',note,req['uid'],now,oid))
            db.db.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',(req['uid'],'order_'+action,oid,now))
        # After the payment is committed: first paid access may join an auto-join stream (own transaction).
        if action=='approve':
            db.enqueue(row['uid'],now,f"Оплата «{row['title']}» подтверждена. Спасибо! "+
                       ('Доступ продлён.' if row['kind']=='subscription' else 'Услуга добавлена в ваш кабинет.'),f'order:{oid}:approved')
            if row['kind']=='service':
                for t in trainers_of(row['uid']):db.enqueue(t,now,f"Оплачена услуга «{row['title']}». Подготовьте её для участницы.",f'order:{oid}:staff:{t}')
        else:
            db.enqueue(row['uid'],now,f'Чек к заявке YW-{oid} вернули на исправление: {note} Загрузите новый чек в разделе «Подписка».',f'order:{oid}:rejected:{now:.0f}')
        if action=='approve' and row['kind']=='subscription' and first_access:
            s=db.auto_join(row['uid'],now)
            if s:db.enqueue(row['uid'],now,f"Вы в потоке «{s['title']}». Старт — {time.strftime('%d.%m',time.gmtime(s['starts']+5*3600))}.")
        return web.json_response({'ok':True})

    def diary_day(data):
        raw=text(data,'day',10)
        try:
            parsed=calendar_date.fromisoformat(raw)
            if parsed.isoformat()!=raw:raise ValueError()
        except ValueError:fail('Проверьте дату')
        return raw

    def require_consent(uid):
        if not db.rows('SELECT 1 FROM account WHERE uid=? AND consent IS NOT NULL',(uid,)):
            fail('Сначала заполните анкету и согласие',409)

    def require_medical(uid):
        require_consent(uid)
        if not db.consent(uid,'medical'):
            fail('Для этого нужно согласие на обработку медицинских данных: Профиль → Мои данные и согласия.',409)

    def consent_version(kind):
        source=config.get('privacy_text','') if kind=='personal' else config.get('medical_consent_text','')
        return hashlib.sha256(source.encode()).hexdigest()[:8] if source else ('демо' if demo else '')

    async def food(req):
        d=await body(req);uid=req['uid'];require_consent(uid)
        if d.get('action')=='delete':
            entry=num(d,'id',1,10**12,True)
            if not db.rows('SELECT 1 FROM food_entries WHERE id=? AND uid=?',(entry,uid)):
                fail('Запись не найдена',404)
            db.run('DELETE FROM food_entries WHERE id=? AND uid=?',(entry,uid))
        else:
            day=diary_day(d);description=text(d,'description',1000)
            values=[None if d.get(k) in (None,'') else num(d,k,0,10000 if k=='calories' else 2000) for k in ('calories','protein','fat','carbs')]
            db.run('INSERT INTO food_entries(uid,day,description,calories,protein,fat,carbs,created) VALUES(?,?,?,?,?,?,?,?)',
                   (uid,day,description,*values,time.time()))
        return web.json_response({'ok':True})

    async def activity(req):
        d=await body(req);uid=req['uid'];require_consent(uid)
        db.run('INSERT INTO activity(uid,day,steps) VALUES(?,?,?) ON CONFLICT(uid,day) DO UPDATE SET steps=excluded.steps',
               (uid,diary_day(d),num(d,'steps',0,200000,True)))
        return web.json_response({'ok':True})

    async def profile(req):
        data=await body(req);uid=req['uid']
        if not (demo or config.get('privacy_text')):fail('Организатор ещё не настроил политику обработки данных',409)
        if data.get('consent') is not True:fail('Необходимо согласие на обработку данных')
        name=text(data,'name',80);goal=text(data,'goal',500);weight=num(data,'start_weight',20,400);height=num(data,'height',100,240)
        answers=validate_answers('intake',data.get('answers'))  # validate everything before writing anything
        now=time.time()
        with db.db:
            db.db.execute('UPDATE users SET name=?,goal=?,start_weight=?,reminders=? WHERE id=?',
                          (name,goal,weight,int(bool(data.get('reminders'))),uid))
            db.db.execute('INSERT INTO account(uid,consent,height) VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET consent=excluded.consent,height=excluded.height',
                          (uid,now,height))
            for q,value in answers:
                if value is None:db.db.execute('DELETE FROM answers WHERE uid=? AND question_id=? AND checkin_id IS NULL',(uid,q['id']))
                else:db.db.execute('''INSERT INTO answers(uid,form,question_id,label,value,created) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(uid,question_id) WHERE checkin_id IS NULL DO UPDATE SET label=excluded.label,value=excluded.value,created=excluded.created''',
                    (uid,'intake',q['id'],q['label'],json.dumps(value,ensure_ascii=False),now))
        db.set_consent(uid,'personal',True,consent_version('personal'),now)
        if data.get('medical') is True:db.set_consent(uid,'medical',True,consent_version('medical'),now)
        return web.json_response({'ok':True})

    async def consent(req):
        """View is in /api/me. Grant or revoke one consent; revoking the personal one closes the app until it is given again."""
        d=await body(req);uid=req['uid'];kind=text(d,'kind',20)
        if kind not in ('personal','medical'):fail('Неизвестное согласие')
        granted=d.get('granted') is True
        if granted and kind=='personal':fail('Согласие на обработку данных даётся в анкете')
        if granted and kind=='medical':require_consent(uid)
        db.set_consent(uid,kind,granted,consent_version(kind))
        return web.json_response({'ok':True})

    async def account_delete(req):
        """The member deletes her own account. Payment records stay for accounting, without the name."""
        d=await body(req);uid=req['uid']
        if req['role']!='member':fail('Аккаунт сотрудника удаляет администратор',409)
        if d.get('confirm')!='УДАЛИТЬ':fail('Чтобы удалить аккаунт, введите слово УДАЛИТЬ',400)
        db.erase_member(uid,(video_dir(),))
        db.log(uid,'account_self_deleted',uid)
        return web.json_response({'ok':True})

    # ---------- Editable questionnaire and surveys ----------
    KINDS=('text','textarea','number','choice','multi','yesno')
    FORMS=('intake','checkin')

    def question_view(q):
        d=dict(q);d['options']=json.loads(d['options']);return d

    def validate_answers(form,raw):
        """Checks answers against the active questions of a form. Returns [(question, value|None)]."""
        raw=raw if isinstance(raw,dict) else {}
        out=[]
        for q in db.rows('SELECT * FROM questions WHERE form=? AND active=1 ORDER BY position,id',(form,)):
            v=raw.get(str(q['id']));label=q['label'];opts=json.loads(q['options'])
            empty=v is None or v=='' or v==[]
            if empty:
                if q['required']:fail(f'Ответьте на вопрос «{label}»')
                out.append((q,None));continue
            if q['kind'] in ('text','textarea'):
                if not isinstance(v,str) or len(v)>(200 if q['kind']=='text' else 2000):fail(f'Проверьте ответ «{label}»')
                v=v.strip()
            elif q['kind']=='number':
                try:
                    if isinstance(v,bool):raise ValueError()
                    v=float(v)
                    if not math.isfinite(v) or (q['min'] is not None and v<q['min']) or (q['max'] is not None and v>q['max']):raise ValueError()
                except (TypeError,ValueError):fail(f'Проверьте число в вопросе «{label}»')
            elif q['kind']=='choice':
                if v not in opts:fail(f'Выберите вариант в вопросе «{label}»')
            elif q['kind']=='multi':
                if not isinstance(v,list) or not all(isinstance(x,str) and x in opts for x in v) or len(set(v))!=len(v):fail(f'Проверьте варианты в вопросе «{label}»')
            elif q['kind']=='yesno':
                if v not in ('Да','Нет'):fail(f'Ответьте «Да» или «Нет»: «{label}»')
            out.append((q,v))
        return out

    async def questions(req):
        require_staff(req,True)
        if req.method=='GET':
            rows=db.rows('SELECT q.*,(SELECT COUNT(*) FROM answers a WHERE a.question_id=q.id) answered FROM questions q ORDER BY form,active DESC,position,id')
            return web.json_response({'questions':[question_view(r) for r in rows]})
        d=await body(req);action=text(d,'action',20);now=time.time()
        if action=='save':
            form=text(d,'form',10);kind=text(d,'kind',10)
            if form not in FORMS or kind not in KINDS:fail('Неверная форма или тип вопроса')
            label=text(d,'label',200);help_=text(d,'help',300,False)
            opts=d.get('options') or []
            if kind in ('choice','multi'):
                if not isinstance(opts,list) or not all(isinstance(o,str) for o in opts):fail('Варианты ответа — список строк')
                opts=[o.strip() for o in opts if o.strip()]
                if len(opts)<2 or len(opts)>20 or len(set(opts))!=len(opts) or any(len(o)>100 for o in opts):fail('Нужно от 2 до 20 разных вариантов, каждый до 100 символов')
            else:opts=[]
            lo=num(d,'min',-1e9,1e9) if kind=='number' and d.get('min') not in (None,'') else None
            hi=num(d,'max',-1e9,1e9) if kind=='number' and d.get('max') not in (None,'') else None
            if lo is not None and hi is not None and lo>hi:fail('Минимум больше максимума')
            values=(form,kind,label,help_,json.dumps(opts,ensure_ascii=False),int(d.get('required') is True),lo,hi,now)
            if d.get('id'):
                qid=num(d,'id',1,10**12,True)
                old=db.rows('SELECT form,kind FROM questions WHERE id=?',(qid,))
                if not old:fail('Вопрос не найден',404)
                # Changing the type would make stored answers unreadable: create a new question instead.
                if (old[0]['form'],old[0]['kind'])!=(form,kind) and db.rows('SELECT 1 FROM answers WHERE question_id=?',(qid,)):fail('На вопрос уже отвечали: тип и форму изменить нельзя. Создайте новый вопрос и уберите старый в архив.',409)
                db.run('UPDATE questions SET form=?,kind=?,label=?,help=?,options=?,required=?,min=?,max=?,updated=? WHERE id=?',values+(qid,))
            else:
                pos=db.rows('SELECT COALESCE(MAX(position),-1)+1 p FROM questions WHERE form=?',(form,))[0]['p']
                qid=db.run('INSERT INTO questions(form,kind,label,help,options,required,min,max,updated,position) VALUES(?,?,?,?,?,?,?,?,?,?)',values+(pos,)).lastrowid
        else:
            qid=num(d,'id',1,10**12,True)
            rows=db.rows('SELECT * FROM questions WHERE id=?',(qid,))
            if not rows:fail('Вопрос не найден',404)
            q=rows[0]
            if action in ('up','down'):
                sib=db.rows('SELECT id,position FROM questions WHERE form=? AND active=1 ORDER BY position,id',(q['form'],))
                ids=[s['id'] for s in sib]
                if qid in ids:
                    i=ids.index(qid);j=i-1 if action=='up' else i+1
                    if 0<=j<len(ids):
                        ids[i],ids[j]=ids[j],ids[i]
                        with db.db:
                            for pos,x in enumerate(ids):db.db.execute('UPDATE questions SET position=? WHERE id=?',(pos,x))
            elif action in ('archive','restore'):db.run('UPDATE questions SET active=?,updated=? WHERE id=?',(int(action=='restore'),now,qid))
            elif action=='delete':
                if db.rows('SELECT 1 FROM answers WHERE question_id=?',(qid,)):fail('На вопрос уже отвечали — уберите его в архив, ответы сохранятся',409)
                db.run('DELETE FROM questions WHERE id=?',(qid,))
            else:fail('Неизвестное действие')
        db.log(req['uid'],'question_'+action,qid)
        return web.json_response({'id':qid})

    async def measure(req):
        data=await body(req);uid=req['uid']
        if not db.rows('SELECT 1 FROM account WHERE uid=? AND consent IS NOT NULL',(uid,)):fail('Сначала заполните анкету и согласие',409)
        extra=[None if data.get(k) in (None,'') else num(data,k,30,300) for k in ('hips','chest')]  # optional volumes
        db.run('INSERT INTO measurements(uid,created,weight,waist,hips,chest) VALUES(?,?,?,?,?,?)',
               (uid,time.time(),num(data,'weight',20,400),num(data,'waist',30,300),*extra))
        return web.json_response({'ok':True})

    async def complete(req):
        data=await body(req);mid=num(data,'id',1,10**9,True);uid=req['uid'];u=db.user(uid)
        mats=db.rows('SELECT * FROM materials WHERE id=? AND program=? AND published=1',(mid,u['program']))
        if not db.active(uid) or not db.program_ready(uid) or not mats or mats[0]['day']>db.day(uid):fail('Материал пока недоступен',403)
        if data.get('done') is True:db.run('INSERT OR IGNORE INTO finished VALUES(?,?,?)',(uid,mid,time.time()))
        else:
            with db.db:
                db.db.execute('DELETE FROM finished WHERE uid=? AND material_id=?',(uid,mid))
                db.db.execute('DELETE FROM reactions WHERE uid=? AND material_id=?',(uid,mid))
        return web.json_response({'ok':True})

    async def reaction(req):
        """Voluntary emotional response after a completed lesson. Not a medical score, not view analytics."""
        data=await body(req);uid=req['uid'];mid=num(data,'id',1,10**9,True);value=data.get('reaction')
        if not db.rows('SELECT 1 FROM finished WHERE uid=? AND material_id=?',(uid,mid)):fail('Сначала отметьте занятие выполненным',409)
        if value is None:db.run('DELETE FROM reactions WHERE uid=? AND material_id=?',(uid,mid))
        elif value in REACTIONS:
            db.run('INSERT INTO reactions VALUES(?,?,?,?) ON CONFLICT(uid,material_id) DO UPDATE SET reaction=excluded.reaction,updated=excluded.updated',(uid,mid,value,time.time()))
        else:fail('Неизвестная реакция')
        return web.json_response({'ok':True})

    async def booking(req):
        data=await body(req);uid=req['uid'];action=text(data,'action',20);now=time.time()
        if req['role']=='doctor' and action in ('done','doctor-cancel'):
            bid=num(data,'id',1,10**12,True)
            with db.db:
                row=db.db.execute("SELECT b.*,s.doctor,s.starts FROM bookings b JOIN slots s ON s.id=b.slot_id WHERE b.id=?",(bid,)).fetchone()
                if not row or row['doctor']!=uid:fail('Запись недоступна',403)
                if row['status']!='booked':fail('Запись уже закрыта',409)
                if action=='done':
                    db.db.execute("UPDATE bookings SET status='done',changed=? WHERE id=?",(now,bid))
                    db.db.execute('UPDATE account SET consultations=MAX(0,consultations-1) WHERE uid=?',(row['uid'],))
                else:db.db.execute("UPDATE bookings SET status='cancelled_by_doctor',changed=? WHERE id=?",(now,bid))
            booking_job(bid,row['uid'],None,None)
            if action=='doctor-cancel':db.enqueue(row['uid'],now,f'Консультация {local_time(row["starts"])} отменена врачом. Выберите другое время в разделе «Здоровье».')
            db.log(uid,'booking_'+action,row['uid'])
            return web.json_response({'ok':True})
        require_medical(uid)
        if action=='book':
            sid=num(data,'slot_id',1,10**12,True);fmt=text(data,'format',20)
            if fmt not in FORMATS:fail('Выберите формат консультации')
            if db.free_consultations(uid,now)<1:fail('Нет свободных консультаций. Оформите консультацию в разделе «Подписка».',409)
            if sid not in {s['id'] for s in member_slots(uid,now)}:fail('Это время уже занято. Выберите другое.',409)
            try:
                with db.db:
                    bid=db.db.execute('INSERT INTO bookings(uid,slot_id,format,created) VALUES(?,?,?,?)',(uid,sid,fmt,now)).lastrowid
            except sqlite3.IntegrityError:fail('Это время уже занято. Выберите другое.',409)
            starts=db.rows('SELECT starts FROM slots WHERE id=?',(sid,))[0]['starts']
            booking_job(bid,uid,starts,fmt);db.log(uid,'booking_book',bid)
            notify_doctor(sid,f'Новая запись: {db.user(uid)["name"]}, {local_time(starts)} (Душанбе), {FORMATS[fmt].lower()}.',f'booking:{bid}:doctor:new')
            return web.json_response({'id':bid})
        bid=num(data,'id',1,10**12,True)
        rows=db.rows("SELECT b.*,s.starts FROM bookings b JOIN slots s ON s.id=b.slot_id WHERE b.id=? AND b.uid=?",(bid,uid))
        if not rows:fail('Запись не найдена',404)
        row=rows[0]
        if row['status']!='booked' or row['starts']<=now:fail('Эту запись уже нельзя изменить',409)
        if action=='cancel':
            db.run("UPDATE bookings SET status='cancelled',changed=? WHERE id=?",(now,bid))
            booking_job(bid,uid,None,None)
            notify_doctor(row['slot_id'],f'Запись на {local_time(row["starts"])} отменена участницей.',f'booking:{bid}:doctor:cancel')
        elif action=='move':
            sid=num(data,'slot_id',1,10**12,True);fmt=data.get('format') or row['format']
            if fmt not in FORMATS:fail('Выберите формат консультации')
            if sid not in {s['id'] for s in member_slots(uid,now)}:fail('Это время уже занято. Выберите другое.',409)
            try:
                with db.db:db.db.execute('UPDATE bookings SET slot_id=?,format=?,changed=? WHERE id=?',(sid,fmt,now,bid))
            except sqlite3.IntegrityError:fail('Это время уже занято. Выберите другое.',409)
            new_start=db.rows('SELECT starts FROM slots WHERE id=?',(sid,))[0]['starts']
            booking_job(bid,uid,new_start,fmt)
            notify_doctor(sid,f'Запись перенесена на {local_time(new_start)} (Душанбе).',f'booking:{bid}:doctor:move:{sid}')
        else:fail('Неизвестное действие')
        db.log(uid,'booking_'+action,bid)
        return web.json_response({'ok':True})

    async def slots(req):
        if req['role']!='doctor':fail('Расписание ведёт врач',403)
        data=await body(req);uid=req['uid'];action=text(data,'action',20)
        if action=='add':
            starts=num(data,'starts',time.time()+600,time.time()+180*86400);minutes=num(data,'minutes',15,180,True)
            clash=db.rows('SELECT 1 FROM slots WHERE doctor=? AND removed=0 AND starts<? AND starts+minutes*60>?',(uid,starts+minutes*60,starts))
            if clash:fail('Это время пересекается с другим окном',409)
            db.run('INSERT INTO slots(doctor,starts,minutes,created) VALUES(?,?,?,?)',(uid,starts,minutes,time.time()))
        elif action=='remove':
            sid=num(data,'id',1,10**12,True)
            if not db.rows('SELECT 1 FROM slots WHERE id=? AND doctor=? AND removed=0',(sid,uid)):fail('Окно не найдено',404)
            if db.rows("SELECT 1 FROM bookings WHERE slot_id=? AND status='booked'",(sid,)):fail('На это время есть запись. Сначала отмените её.',409)
            db.run('UPDATE slots SET removed=1 WHERE id=?',(sid,))
        else:fail('Неизвестное действие')
        return web.json_response({'ok':True})

    async def streams(req):
        require_staff(req,True);d=await body(req);action=text(d,'action',20);now=time.time()
        if action=='save':
            title=text(d,'title',80);program=text(d,'program',40)
            if not db.rows('SELECT 1 FROM materials WHERE program=?',(program,)):fail('В программе нет материалов — сначала добавьте их')
            starts=num(d,'starts',now-366*86400,now+366*86400)
            capacity=num(d,'capacity',1,10000,True) if d.get('capacity') not in (None,'',0) else None
            auto=int(d.get('auto_join') is True)
            if d.get('id'):
                sid=num(d,'id',1,10**12,True)
                if not db.rows('SELECT 1 FROM streams WHERE id=?',(sid,)):fail('Поток не найден',404)
                members=db.rows('SELECT COUNT(*) n FROM users WHERE stream_id=?',(sid,))[0]['n']
                if capacity and members>capacity:fail(f'В потоке уже {members} участниц — места меньше нельзя',409)
                with db.db:
                    db.db.execute('UPDATE streams SET title=?,program=?,starts=?,capacity=?,auto_join=? WHERE id=?',(title,program,starts,capacity,auto,sid))
                    # Moving the start date moves day 1 for everyone in the stream.
                    db.db.execute('UPDATE users SET program=?,started=? WHERE stream_id=?',(program,starts,sid))
            else:
                sid=db.run('INSERT INTO streams(title,program,starts,capacity,auto_join,created) VALUES(?,?,?,?,?,?)',(title,program,starts,capacity,auto,now)).lastrowid
        elif action in ('close','open'):
            sid=num(d,'id',1,10**12,True)
            db.run('UPDATE streams SET status=? WHERE id=?',('closed' if action=='close' else 'open',sid))
        else:fail('Неизвестное действие')
        db.log(req['uid'],'stream_'+action,sid)
        return web.json_response({'id':sid})

    async def events(req):
        require_staff(req,True);d=await body(req);action=text(d,'action',20);now=time.time()
        if action=='create':
            title=text(d,'title',120);starts=num(d,'starts',now-3600,now+366*86400);url=safe_url(text(d,'url',1000,False))
            sid=num(d,'stream',0,10**12,True) if d.get('stream') else 0
            if sid and not db.rows('SELECT 1 FROM streams WHERE id=?',(sid,)):fail('Поток не найден',404)
            eid=db.run('INSERT INTO events(title,starts,url,stream_id) VALUES(?,?,?,?)',(title,starts,url,sid or None)).lastrowid
            members=db.rows('SELECT id FROM users WHERE stream_id=?',(sid,)) if sid else db.rows('SELECT id FROM users WHERE until>0')
            for m in members:
                if role(m['id'])=='member' and db.active(m['id']):
                    db.enqueue(m['id'],max(now,starts-3600),f'Через час: «{title}» ({local_time(starts)}, время Душанбе). Ссылка — в разделе «План».',f'event:{eid}:1h:{int(starts)}:{m["id"]}')  # same key as Service.plan_reminders: one reminder, not two
        elif action=='delete':
            eid=num(d,'id',1,10**12,True)
            db.run('DELETE FROM events WHERE id=?',(eid,))
            db.run("UPDATE jobs SET status='cancelled' WHERE key LIKE ? AND status='pending'",(f'event:{eid}:%',))
        else:fail('Неизвестное действие')
        db.log(req['uid'],'event_'+action,eid)
        return web.json_response({'id':eid})

    async def settings(req):
        require_staff(req,True);data=await body(req)
        if 'grace_days' in data:
            db.set_setting('grace_days',str(num(data,'grace_days',0,30,True)));db.log(req['uid'],'setting_grace_days')
            if 'program_assignment' not in data:return web.json_response({'ok':True})
        mode=text(data,'program_assignment',10)
        if mode not in ('auto','manual'):fail('Выберите auto или manual')
        if mode=='manual':
            # Members who already train keep their program; only new members wait for assignment.
            db.run('UPDATE users SET assigned=started WHERE assigned IS NULL AND started>0')
        db.set_setting('program_assignment',mode);db.log(req['uid'],'setting_program_assignment')
        return web.json_response({'ok':True})

    async def checkin(req):
        data=await body(req);uid=req['uid'];require_medical(uid)  # wellbeing and health answers are medical data
        energy=num(data,'energy',1,5,True);mood=num(data,'mood',1,5,True);note=text(data,'note',500,False)
        answers=validate_answers('checkin',data.get('answers'));now=time.time()
        with db.db:
            cid=db.db.execute('INSERT INTO checkins(uid,created,energy,mood,note) VALUES(?,?,?,?,?)',(uid,now,energy,mood,note)).lastrowid
            for q,value in answers:
                if value is not None:db.db.execute('INSERT INTO answers(uid,form,question_id,label,value,created,checkin_id) VALUES(?,?,?,?,?,?,?)',
                                                   (uid,'checkin',q['id'],q['label'],json.dumps(value,ensure_ascii=False),now,cid))
        return web.json_response({'ok':True})

    async def staff_data(req):
        require_staff(req);uid=req['uid'];r=req['role']
        ids=db.rows('SELECT id FROM users ORDER BY id') if r=='admin' else db.rows('SELECT uid AS id FROM assignments WHERE staff_id=?',(uid,))
        members=[]
        for i in ids:
            if role(i['id'])!='member':continue
            u=user_view(i['id']);u['measurements']=[dict(x) for x in db.rows('SELECT created,weight,waist,hips,chest FROM measurements WHERE uid=? ORDER BY created DESC LIMIT 10',(i['id'],))]
            u['completed']=db.rows('SELECT COUNT(*) n FROM finished WHERE uid=?',(i['id'],))[0]['n']
            u['medical_consent']=db.consent(i['id'],'medical')
            if r=='doctor':u['documents']=[dict(x) for x in db.rows('SELECT id,title,created FROM documents WHERE uid=?',(i['id'],))] if u['medical_consent'] else []
            # Questionnaire answers as asked at the time (label snapshot), plus the latest survey.
            u['answers']=[{'label':x['label'],'value':json.loads(x['value'])} for x in db.rows(
                'SELECT a.label,a.value FROM answers a LEFT JOIN questions q ON q.id=a.question_id WHERE a.uid=? AND a.checkin_id IS NULL ORDER BY q.position,a.id',(i['id'],))]
            last=db.rows('SELECT id,created,energy,mood,note FROM checkins WHERE uid=? ORDER BY id DESC LIMIT 1',(i['id'],)) if db.consent(i['id'],'medical') else []
            u['last_checkin']={**dict(last[0]),'answers':[{'label':x['label'],'value':json.loads(x['value'])} for x in db.rows('SELECT label,value FROM answers WHERE checkin_id=? ORDER BY id',(last[0]['id'],))]} if last else None
            members.append(u)
        return web.json_response({'members':members,'materials':[dict(x) for x in db.rows('SELECT id,program,day,title,kind,minutes,body,url,published,video_duration,video_size,video_file IS NOT NULL has_video FROM materials ORDER BY program,day')] if r=='admin' else [],
            'jobs':[dict(x) for x in db.rows('SELECT id,uid,due,body,status FROM jobs ORDER BY id DESC LIMIT 30')] if r=='admin' else [],
            'staff':[dict(x) for x in db.rows('SELECT s.uid,s.role,u.name FROM staff s LEFT JOIN users u ON u.id=s.uid')] if r=='admin' else [],
            'audit':[dict(x) for x in db.rows('SELECT * FROM audit ORDER BY id DESC LIMIT 20')] if r=='admin' else [],
            # The doctor sees own windows and who booked them; admins see the load without medical content.
            'schedule':[dict(x) for x in db.rows('''SELECT s.id,s.starts,s.minutes,s.doctor,b.id booking_id,b.format,b.uid,u.name
                FROM slots s LEFT JOIN bookings b ON b.slot_id=s.id AND b.status='booked' LEFT JOIN users u ON u.id=b.uid
                WHERE s.removed=0 AND s.starts>? AND (s.doctor=? OR ?='admin') ORDER BY s.starts LIMIT 200''',(time.time()-3*3600,uid,r))] if r in ('doctor','admin') else [],
            'program_assignment':db.setting('program_assignment','auto'),'grace_days':db.grace_days(),
            'backup':json.loads(db.setting('backup_last','null')) if r=='admin' else None,
            'backup_external':bool(config.get('backup_dir')) if r=='admin' else None,
            'streams':[dict(x) for x in db.rows('SELECT s.*,(SELECT COUNT(*) FROM users u WHERE u.stream_id=s.id) members FROM streams s ORDER BY s.status,s.starts')] if r=='admin' else [],
            'events':[dict(x) for x in db.rows('SELECT e.*,s.title stream FROM events e LEFT JOIN streams s ON s.id=e.stream_id WHERE e.starts>? ORDER BY e.starts LIMIT 50',(time.time()-86400,))] if r=='admin' else [],
            # Trainer: reports of assigned members. Admin: existence and status only (no playback).
            'videos':[dict(x) for x in db.rows('''SELECT v.id,v.uid,u.name,m.title material,v.note,v.size,v.created,v.status,v.feedback,v.reviewed
                FROM video_reports v LEFT JOIN users u ON u.id=v.uid LEFT JOIN materials m ON m.id=v.material_id
                WHERE v.deleted IS NULL AND (?='admin' OR v.uid IN (SELECT uid FROM assignments WHERE staff_id=?)) ORDER BY v.status='reviewed',v.id DESC LIMIT 100''',(r,uid))] if r in ('trainer','admin') else []})

    async def member_action(req):
        require_staff(req);data=await body(req);target=num(data,'uid',1,10**16,True);action=text(data,'action',40)
        if not db.user(target) or not allowed(req['uid'],target,action=='consultation'):fail('Участница недоступна',403)
        if action=='consultation':
            if req['role']!='doctor':fail('Доступно доктору',403)
            db.run('INSERT OR IGNORE INTO account(uid) VALUES(?)',(target,))
            db.run('UPDATE account SET consultations=MAX(0,consultations-1) WHERE uid=?',(target,))
        else:
            require_staff(req,True)
            if action=='grant':db.grant(target,num(data,'days',1,366,True))
            elif action=='revoke':db.run('UPDATE users SET until=0 WHERE id=?',(target,))
            elif action=='assign':
                program=text(data,'program',40)
                if not db.rows('SELECT 1 FROM materials WHERE program=?',(program,)):fail('Добавьте материалы программы')
                db.run('UPDATE users SET program=?,started=?,assigned=? WHERE id=?',(program,time.time(),time.time(),target))
                db.enqueue(target,time.time(),'Ваша программа назначена. Откройте Your Way, чтобы начать первое занятие.')
            elif action=='erase':
                # Deletion of personal data on the member's request. Irreversible: typed confirmation required.
                if data.get('confirm')!='УДАЛИТЬ':fail('Для удаления введите слово УДАЛИТЬ')
                if role(target)!='member':fail('Данные сотрудника так не удаляются',409)
                db.erase_member(target,(video_dir(),))
                if ws:demo_workspaces.CURRENT.get().used=None;ws._total=None  # recount stored bytes after the erase
            elif action=='stream':
                sid=num(data,'stream',0,10**12,True)
                if sid==0:db.run('UPDATE users SET stream_id=NULL WHERE id=?',(target,))
                else:
                    try:s=db.join_stream(target,sid)
                    except ValueError as e:fail(str(e),409)
                    db.enqueue(target,time.time(),f"Вы в потоке «{s['title']}». Старт — {time.strftime('%d.%m',time.gmtime(s['starts']+5*3600))}.")
            elif action=='consultations':
                count=num(data,'count',0,100,True)
                db.run('INSERT INTO account(uid,consultations) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET consultations=excluded.consultations',(target,count))
            else:fail('Неизвестное действие')
        db.log(req['uid'],action,target)
        return web.json_response({'ok':True})

    async def material(req):
        require_staff(req,True);d=await body(req)
        values=(text(d,'program',40),num(d,'day',1,366,True),text(d,'title',120),text(d,'kind',40),
                num(d,'minutes',0,300,True),text(d,'body',10000,False),safe_url(text(d,'url',1000,False)),int(d.get('published',True) is True))
        if d.get('id'):
            db.run('UPDATE materials SET program=?,day=?,title=?,kind=?,minutes=?,body=?,url=?,published=? WHERE id=?',values+(num(d,'id',1,10**9,True),))
        else:db.run('INSERT INTO materials(program,day,title,kind,minutes,body,url,published) VALUES(?,?,?,?,?,?,?,?)',values)
        db.log(req['uid'],'material')
        return web.json_response({'ok':True})

    async def staff_role(req):
        require_staff(req,True);d=await body(req);uid=num(d,'uid',1,10**16,True);r=text(d,'role',20)
        if r not in ('trainer','doctor','partner','member'):fail('Допустимы роли trainer, doctor, partner, member')
        if not db.user(uid):fail('Сотрудник должен запустить бота')
        if uid in admins:fail('Владелец задаётся в config.json')
        targets=[]
        for target in str(d.get('members','')).split(','):
            if target.strip():
                if not target.strip().isdigit() or not db.user(int(target)):fail('Неизвестный ID участницы')
                targets.append(int(target))
        with db.db:
            db.db.execute('DELETE FROM staff WHERE uid=?',(uid,))
            if r!='member':db.db.execute('INSERT INTO staff VALUES(?,?)',(uid,r))
            db.db.execute('DELETE FROM assignments WHERE staff_id=?',(uid,))
            if r!='member':
                db.db.executemany('INSERT OR IGNORE INTO assignments VALUES(?,?)',[(uid,t) for t in targets])
        if r=='partner':db.partner_code(uid)
        db.log(req['uid'],'staff_role',uid)
        return web.json_response({'ok':True})

    # ---------- Telegram community (the bot does the Telegram part, see community.py) ----------
    def community_view(uid,u):
        link=db.setting('community_link','');row=db.rows('SELECT status,note FROM community WHERE uid=?',(uid,))
        return {'available':bool(link),'link':link if u['active'] and u['account'].get('consent') else '',
                'status':row[0]['status'] if row else None,'note':row[0]['note'] if row else ''}

    async def community_admin(req):
        require_staff(req,True)
        if req.method=='GET':
            return web.json_response({'configured':db.setting('community_configured','0')=='1','link':db.setting('community_link',''),
                'error':db.setting('community_error',''),
                'members':[dict(r) for r in db.rows('SELECT c.uid,c.status,c.updated,c.note,u.name,u.until FROM community c LEFT JOIN users u ON u.id=c.uid ORDER BY c.updated DESC LIMIT 300')]})
        d=await body(req);action=text(d,'action',20)
        if action=='remove':
            uid=num(d,'uid',1,10**16,True)
            if not db.rows("SELECT 1 FROM community WHERE uid=? AND status='member'",(uid,)):fail('Участница не в сообществе',404)
            db.run("UPDATE community SET status='remove_requested',updated=? WHERE uid=?",(time.time(),uid))
        elif action=='reset-link':db.set_setting('community_link_reset','1')
        else:fail('Неизвестное действие')
        db.log(req['uid'],'community_'+action)
        return web.json_response({'ok':True})

    # ---------- Video reports to the trainer ----------
    class Reservation:
        """Bytes held for one upload in the public demo: taken as they arrive, committed when stored,
        released on any error or dropped connection. Does nothing outside the public demo."""
        def __init__(self):
            self.w=demo_workspaces.CURRENT.get() if ws else None;self.n=0
        def take(self,n):
            if not ws or not n:return
            try:ws.reserve(self.w,n)
            except demo_workspaces.QuotaError as e:fail(e.message,e.status)
            self.n+=n
        def commit(self,delta):
            if ws:ws.commit(self.w,self.n,delta)
            self.n=0
        def release(self):
            if ws and self.n:ws.release(self.w,self.n)
            self.n=0

    def counted_size(path):
        """Bytes a stored file counts toward the demo limit (shared demo clips are hard links and count as 0)."""
        if path is None:return 0
        try:st=path.stat()
        except FileNotFoundError:return 0
        return st.st_size if st.st_nlink==1 else 0

    def freed(n):
        if ws and n:ws.adjust(demo_workspaces.CURRENT.get(),-n)

    async def read_field(part,limit):
        data=b''
        while chunk:=await part.read_chunk(1024):
            data+=chunk
            if len(data)>limit:fail('Слишком длинное поле в запросе')
        return data.decode('utf-8').strip()

    async def receive_video(req,folder,limit,known_fields,res):
        """Exactly one 'file' part and each known field at most once; anything else refuses the whole request.
        Every chunk is reserved before it is written. On any failure nothing is left on disk or reserved."""
        fields={};saved=None;tmp=None
        try:
            async for part in await req.multipart():
                if part.name=='file':
                    if saved or tmp:fail('Можно отправить только один файл')
                    folder.mkdir(parents=True,exist_ok=True)
                    name=secrets.token_hex(16);tmp=folder/(name+'.part');size=0;head=b''
                    with open(tmp,'wb') as out:
                        while chunk:=await part.read_chunk(256*1024):
                            size+=len(chunk)
                            if size>limit:fail(f'Видео должно быть не больше {max(1,limit//1024**2)} МБ',413)
                            res.take(len(chunk))
                            if len(head)<16:head+=chunk[:16-len(head)]
                            out.write(chunk)
                    mime=video_kind(head)
                    if not mime:fail('Нужно видео MP4, MOV или WebM')
                    tmp.rename(folder/name);tmp=None;saved=(name,size,mime)
                elif part.name in known_fields and part.name not in fields:
                    fields[part.name]=await read_field(part,known_fields[part.name])
                else:fail('Лишние данные в запросе')
            if not saved:fail('Выберите видео')
            return saved,fields
        except BaseException:
            if tmp is not None:tmp.unlink(missing_ok=True)
            if saved:(folder/saved[0]).unlink(missing_ok=True)
            res.release()
            raise

    VIDEO_MAX=int(config.get('video_max_mb',100))*1024**2
    RETENTION=int(config.get('video_retention_days',30))

    def video_kind(head):
        # MP4/MOV share the ISO-BMFF 'ftyp' box; WebM starts with the EBML magic.
        if head[4:8]==b'ftyp':return 'video/quicktime' if head[8:10]==b'qt' else 'video/mp4'
        if head.startswith(b'\x1aE\xdf\xa3'):return 'video/webm'
        return None

    def trainers_of(uid):
        return [r['staff_id'] for r in db.rows("SELECT a.staff_id FROM assignments a JOIN staff s ON s.uid=a.staff_id AND s.role='trainer' WHERE a.uid=?",(uid,))]

    async def menu_request(req):
        # Figma «Персональное меню»: no AI menu is generated — the request goes to the assigned trainer.
        uid=req['uid'];require_consent(uid)
        trainers=trainers_of(uid)
        if not trainers:fail('Тренер ещё не назначен — попросите меню, когда команда назначит тренера',409)
        if db.rows("SELECT 1 FROM audit WHERE actor=? AND action='menu_request' AND created>?",(uid,time.time()-7*86400)):
            fail('Запрос уже отправлен на этой неделе — тренер ответит в Telegram',409)
        name=db.user(uid)['name'] or 'Участница'
        for t in trainers:db.enqueue(t,time.time(),f'{name} просит персональное меню. Ответьте ей в Telegram.')
        db.log(uid,'menu_request',0)
        return web.json_response({'ok':True})

    def video_row(vid):
        rows=db.rows('SELECT * FROM video_reports WHERE id=?',(vid,))
        if not rows:fail('Видео не найдено',404)
        return rows[0]

    def can_watch(req,row):
        # Owner or an assigned trainer. Admins see that a report exists, not the video itself.
        return row['uid']==req['uid'] or (req['role']=='trainer' and allowed(req['uid'],row['uid']))

    async def video_upload(req):
        uid=req['uid'];require_consent(uid)
        trainers=trainers_of(uid)
        if not trainers:fail('Тренер ещё не назначен. Видео можно будет отправить после назначения.',409)
        if db.rows('SELECT COUNT(*) n FROM video_reports WHERE uid=? AND created>?',(uid,time.time()-86400))[0]['n']>=5:fail('Не больше 5 видео в сутки',429)
        res=Reservation();saved=None
        try:
            saved,fields=await receive_video(req,video_dir(),VIDEO_MAX,{'note':4100,'material_id':20},res)
            # No await from here to the commit.
            note=fields.get('note','')
            if len(note)>1000:fail('Комментарий не длиннее 1000 символов')
            mid=int(fields['material_id']) if fields.get('material_id','').isdigit() else None
            if mid and not db.rows('SELECT 1 FROM materials WHERE id=?',(mid,)):mid=None
            name,size,mime=saved
            vid=db.run('INSERT INTO video_reports(uid,material_id,note,file,mime,size,created,trainer) VALUES(?,?,?,?,?,?,?,?)',
                       (uid,mid,note,name,mime,size,time.time(),trainers[0])).lastrowid
            res.commit(size)
        except BaseException:
            if saved:(video_dir()/saved[0]).unlink(missing_ok=True)
            res.release()
            raise
        for t in trainers:db.enqueue(t,time.time(),'Новое видео от участницы ждёт ответа в кабинете тренера.')
        db.log(uid,'video_upload',vid)
        return web.json_response({'id':vid})

    async def video_link(req):
        row=video_row(int(req.match_info['id']))
        if not can_watch(req,row):fail('Видео недоступно',403)
        if row['deleted']:fail('Видео удалено по сроку хранения',410)
        exp=int(time.time())+600
        sig=hmac.new(db.media_secret().encode(),f"{row['id']}:{exp}".encode(),hashlib.sha256).hexdigest()
        if req['uid']!=row['uid']:db.log(req['uid'],'video_view',row['uid'])
        return web.json_response({'url':f"/media/video/{row['id']}?exp={exp}&sig={sig}"})

    async def media_video(req):
        vid=int(req.match_info['id'])
        try:exp=int(req.query.get('exp',''))
        except ValueError:raise web.HTTPForbidden()
        good=hmac.new(db.media_secret().encode(),f'{vid}:{exp}'.encode(),hashlib.sha256).hexdigest()
        if exp<time.time() or not hmac.compare_digest(good,req.query.get('sig','')):raise web.HTTPForbidden()
        rows=db.rows('SELECT file,mime FROM video_reports WHERE id=? AND deleted IS NULL',(vid,))
        if not rows or not rows[0]['file']:raise web.HTTPNotFound()
        return web.FileResponse(video_dir()/rows[0]['file'],headers={'Content-Type':rows[0]['mime'],'Content-Disposition':'inline'})

    # ---------- Lesson videos: hosting, protected playback, view analytics ----------
    LESSON_MAX=int(config.get('lesson_video_max_mb',1024))*1024**2
    def attach_demo_clips():
        # Demo lessons get a short clearly labelled clip so the player, resume and viewing analytics can be tried.
        clip=ROOT/'demo-assets'/'lesson-demo.webm'
        if not (demo and config.get('demo_clips') and clip.exists()):return
        lesson_dir().mkdir(parents=True,exist_ok=True)
        for r in db.rows("SELECT id FROM materials WHERE video_file IS NULL AND kind IN ('Тренировка','Растяжка')"):
            name=secrets.token_hex(16);demo_workspaces.link_or_copy(clip,lesson_dir()/name)
            db.run('UPDATE materials SET video_file=?,video_mime=?,video_size=?,video_duration=? WHERE id=?',(name,'video/webm',clip.stat().st_size,30.0,r['id']))
    def add_demo_examples():
        # Extended demo: fictional participants, payments, videos, bookings, analytics — so no tab is empty.
        if demo and config.get('demo_examples'):
            demo_examples.add_examples(db,video_dir(),ROOT/'demo-assets'/'lesson-demo.webm')
    def seed_workspace(w):
        token=demo_workspaces.CURRENT.set(w)
        try:w.db.seed_demo();attach_demo_clips();add_demo_examples();attach_demo_clips()  # clips for week-2 lessons too
        finally:demo_workspaces.CURRENT.reset(token)
    if not ws:attach_demo_clips();add_demo_examples();attach_demo_clips()

    def unlocked_material(uid,mid):
        """Same rules as the lesson list: published, own program, active access, program ready, day reached."""
        u=db.user(uid);rows=db.rows('SELECT * FROM materials WHERE id=? AND program=? AND published=1',(mid,u['program']))
        if not rows or not db.active(uid) or not db.program_ready(uid) or rows[0]['day']>db.day(uid):return None
        return rows[0]

    async def lesson_video_upload(req):
        require_staff(req,True)
        res=Reservation();saved=None
        try:
            saved,fields=await receive_video(req,lesson_dir(),LESSON_MAX,{'material_id':30,'duration':30},res)
            # No await from here to the commit.
            try:mid=int(fields.get('material_id','0'));duration=float(fields.get('duration','0'))
            except ValueError:fail('Проверьте занятие и длительность')
            if not math.isfinite(duration) or not 1<=duration<=6*3600:fail('Не удалось определить длительность видео')
            old=db.rows('SELECT video_file FROM materials WHERE id=?',(mid,))
            if not old:fail('Занятие не найдено',404)
            old_path=lesson_dir()/old[0]['video_file'] if old[0]['video_file'] else None
            name,size,mime=saved
            db.run('UPDATE materials SET video_file=?,video_mime=?,video_size=?,video_duration=? WHERE id=?',(name,mime,size,duration,mid))
            res.commit(size-counted_size(old_path))   # the replaced file is removed right below
        except BaseException:
            if saved:(lesson_dir()/saved[0]).unlink(missing_ok=True)
            res.release()
            raise
        if old_path:old_path.unlink(missing_ok=True)
        db.log(req['uid'],'lesson_video_upload',mid)
        return web.json_response({'ok':True})

    async def lesson_video_delete(req):
        require_staff(req,True);d=await body(req);mid=num(d,'material_id',1,10**12,True)
        row=db.rows('SELECT video_file FROM materials WHERE id=?',(mid,))
        if not row or not row[0]['video_file']:fail('У занятия нет видео',404)
        path=lesson_dir()/row[0]['video_file'];freed(counted_size(path));path.unlink(missing_ok=True)
        db.run('UPDATE materials SET video_file=NULL,video_mime=NULL,video_size=NULL WHERE id=?',(mid,))  # duration kept for old analytics
        db.log(req['uid'],'lesson_video_delete',mid)
        return web.json_response({'ok':True})

    def sign(kind,ident,exp):
        return hmac.new(db.media_secret().encode(),f'{kind}:{ident}:{exp}'.encode(),hashlib.sha256).hexdigest()

    async def lesson_link(req):
        mid=int(req.match_info['id']);uid=req['uid']
        if req['role'] in ('admin','trainer'):
            rows=db.rows('SELECT * FROM materials WHERE id=?',(mid,));row=rows[0] if rows else None
        else:row=unlocked_material(uid,mid)
        if not row:fail('Занятие пока недоступно',403)
        if not row['video_file']:fail('К занятию не прикреплено видео',404)
        exp=int(time.time())+900
        w=db.watch_summary(uid,mid,row['video_duration']) if req['role']=='member' else None
        resume=w['last_position'] if w and not w['completed'] and w['last_position']<row['video_duration']-10 else 0
        # The link names the viewer: every range request re-checks her access (subscription end stops playback).
        return web.json_response({'url':f'/media/lesson/{mid}?u={uid}&exp={exp}&sig={sign("lesson",f"{mid}:{uid}",exp)}','duration':row['video_duration'],
                                  'expires_in':exp-int(time.time()),
                                  'resume_at':resume,'track':req['role']=='member'})

    async def media_lesson(req):
        mid=int(req.match_info['id'])
        try:exp=int(req.query.get('exp',''));viewer=int(req.query.get('u',''))
        except ValueError:raise web.HTTPForbidden()
        if exp<time.time() or not hmac.compare_digest(sign('lesson',f'{mid}:{viewer}',exp),req.query.get('sig','')):raise web.HTTPForbidden()
        if role(viewer)=='member' and not unlocked_material(viewer,mid):raise web.HTTPForbidden()  # access ended mid-lesson
        rows=db.rows('SELECT video_file,video_mime FROM materials WHERE id=?',(mid,))
        if not rows or not rows[0]['video_file']:raise web.HTTPNotFound()
        return web.FileResponse(lesson_dir()/rows[0]['video_file'],headers={'Content-Type':rows[0]['video_mime'],'Content-Disposition':'inline'})

    async def watch(req):
        """Player reports watched intervals and events. Plausibility: no more new time than wall-clock × speed allows."""
        if req['role']!='member':return web.json_response({'ok':True,'tracked':False})
        d=await body(req);uid=req['uid'];mid=num(d,'material_id',1,10**12,True);now=time.time()
        row=unlocked_material(uid,mid)
        if not row or not row['video_duration']:fail('Занятие недоступно',403)
        dur=row['video_duration'];sid=text(d,'session',64)
        if not 8<=len(sid)<=64 or not all(c.isalnum() or c=='-' for c in sid):fail('Неверная сессия')
        raw=d.get('intervals') or []
        if not isinstance(raw,list) or len(raw)>300:fail('Слишком много интервалов')
        try:ivs=[[max(0.0,float(a)),min(dur,float(b))] for a,b in raw]
        except (TypeError,ValueError):fail('Неверные интервалы')
        if any(not (math.isfinite(a) and math.isfinite(b)) for a,b in ivs):fail('Неверные интервалы')
        rate=num(d,'rate',0.25,4) if d.get('rate') is not None else 1
        counts={k:num(d,k,0,1000,True) if d.get(k) is not None else 0 for k in ('pauses','seeks','rate_changes')}
        pos=min(dur,num(d,'position',0,10**6)) if d.get('position') is not None else 0
        prev=db.rows('SELECT * FROM watch_sessions WHERE id=?',(sid,))
        if prev and (prev[0]['uid']!=uid or prev[0]['material_id']!=mid):fail('Неверная сессия',403)
        elapsed=now-(prev[0]['updated'] if prev else now-60)
        new=sum(b-a for a,b in Service.merge(ivs))
        if new>elapsed*max(rate,1)*1.5+15:fail('Данные просмотра не сходятся со временем',400)
        cov=Service.merge((json.loads(prev[0]['coverage']) if prev else [])+ivs)
        if prev:
            p=prev[0]
            db.run('UPDATE watch_sessions SET updated=?,coverage=?,last_position=?,pauses=?,seeks=?,rate_changes=?,max_rate=?,ended=? WHERE id=?',
                   (now,json.dumps(cov),pos,p['pauses']+counts['pauses'],p['seeks']+counts['seeks'],p['rate_changes']+counts['rate_changes'],
                    max(p['max_rate'],rate),int(p['ended'] or d.get('ended') is True),sid))
        else:
            db.run('INSERT INTO watch_sessions(id,uid,material_id,started,updated,coverage,last_position,pauses,seeks,rate_changes,max_rate,ended) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (sid,uid,mid,now,now,json.dumps(cov),pos,counts['pauses'],counts['seeks'],counts['rate_changes'],rate,int(d.get('ended') is True)))
        w=db.watch_summary(uid,mid,dur)
        return web.json_response({'ok':True,'percent':w['percent'],'completed':w['completed']})

    def visible_members(req):
        r=req['role']
        if r=='admin':ids=[x['id'] for x in db.rows('SELECT id FROM users')]
        elif r=='trainer':ids=[x['uid'] for x in db.rows('SELECT uid FROM assignments WHERE staff_id=?',(req['uid'],))]
        else:fail('Аналитика доступна администратору и тренеру',403)
        return [i for i in ids if role(i)=='member']

    async def analytics(req):
        members=visible_members(req);names={u['id']:u['name'] for u in db.rows('SELECT id,name FROM users')}
        done={(r['uid'],r['material_id']) for r in db.rows('SELECT uid,material_id FROM finished')}
        out=[]
        for m in db.rows('SELECT id,program,day,title,kind,video_duration,video_file FROM materials WHERE video_duration IS NOT NULL ORDER BY program,day'):
            views=[(uid,db.watch_summary(uid,m['id'],m['video_duration'])) for uid in members]
            views=[(uid,w) for uid,w in views if w]
            n=len(views);buckets=[0]*20;dur=m['video_duration']
            for _,w in views:
                for i in range(20):
                    mid_t=(i+.5)*dur/20
                    if any(a<=mid_t<=b for a,b in w['coverage']):buckets[i]+=1
            out.append({'id':m['id'],'title':m['title'],'day':m['day'],'program':m['program'],'duration':dur,'has_file':bool(m['video_file']),
                'viewers':n,'avg_percent':round(sum(w['percent'] for _,w in views)/n) if n else 0,
                'completed':sum(1 for _,w in views if w['completed']),'avg_pauses':round(sum(w['pauses'] for _,w in views)/n,1) if n else 0,
                'rewatched':sum(1 for _,w in views if w['sessions']>1),'faster':sum(1 for _,w in views if w['max_rate']>1),
                'retention':[round(b/n*100) if n else 0 for b in buckets],
                'members':[{'uid':uid,'name':names.get(uid,''),'percent':w['percent'],'sessions':w['sessions'],'pauses':w['pauses'],'seeks':w['seeks'],
                            'max_rate':w['max_rate'],'last_viewed':w['last_viewed'],'completed':w['completed'],'marked_done':(uid,m['id']) in done} for uid,w in views]})
        return web.json_response({'materials':out,'members_total':len(members)})

    async def video_review(req):
        if req['role']!='trainer':fail('Отвечает назначенный тренер',403)
        d=await body(req);row=video_row(num(d,'id',1,10**12,True))
        if not allowed(req['uid'],row['uid']):fail('Участница не назначена вам',403)
        feedback=text(d,'feedback',2000)
        db.run("UPDATE video_reports SET status='reviewed',feedback=?,trainer=?,reviewed=? WHERE id=?",(feedback,req['uid'],time.time(),row['id']))
        db.enqueue(row['uid'],time.time(),'Тренер ответил на ваше видео. Ответ — в разделе «Видео тренеру».')
        db.log(req['uid'],'video_review',row['uid'])
        return web.json_response({'ok':True})

    async def video_delete(req):
        d=await body(req);row=video_row(num(d,'id',1,10**12,True))
        if row['uid']!=req['uid']:fail('Удалить может только автор',403)
        if not row['deleted']:
            size=counted_size(video_dir()/row['file']) if row['file'] else 0
            db.delete_video_file(video_dir(),row['id'],row['file']);freed(size)
        db.log(req['uid'],'video_delete',row['id'])
        return web.json_response({'ok':True})

    # ---------- Partner programme ----------
    def partner_totals(pid,now):
        out={}
        for c in db.rows('SELECT amount,currency,available_at,payout_id FROM commissions WHERE partner=?',(pid,)):
            t=out.setdefault(c['currency'],{'currency':c['currency'],'hold':0,'available':0,'paid':0})
            t['paid' if c['payout_id'] else 'available' if c['available_at']<=now else 'hold']+=c['amount']
        return list(out.values())

    def partner_terms():
        return {'percent':db.setting('partner_percent',''),'hold_days':db.setting('partner_hold_days','14')}

    async def partner(req):
        if req['role']!='partner':fail('Раздел для партнёров',403)
        uid=req['uid'];now=time.time()
        if req.method=='POST':
            d=await body(req)
            db.run('UPDATE partners SET payout_details=? WHERE uid=?',(text(d,'payout_details',300,False),uid))
            return web.json_response({'ok':True})
        code=db.partner_code(uid);bot=config.get('bot_username','v_svoem_tempe_fit_bot')
        p=db.rows('SELECT payout_details FROM partners WHERE uid=?',(uid,))[0]
        # Referred people are shown without surnames or contacts: first letter of the name only.
        refs=[{'name':(r['name'] or '·')[:1]+'.','created':r['created'],'paid':bool(r['paid'])} for r in db.rows(
            "SELECT u.name,r.created,EXISTS(SELECT 1 FROM orders o WHERE o.uid=r.uid AND o.status='approved') paid FROM referrals r LEFT JOIN users u ON u.id=r.uid WHERE r.partner=? ORDER BY r.created DESC LIMIT 200",(uid,))]
        return web.json_response({'code':code,'bot_link':f'https://t.me/{bot}?start=ref_{code}','app_link':f'https://t.me/{bot}?startapp=ref_{code}',
            'payout_details':p['payout_details'],'terms':partner_terms(),'totals':partner_totals(uid,now),'referrals':refs,
            'commissions':[dict(r) for r in db.rows('SELECT id,amount,currency,percent,created,available_at,payout_id FROM commissions WHERE partner=? ORDER BY id DESC LIMIT 200',(uid,))],
            'payouts':[dict(r) for r in db.rows('SELECT id,amount,currency,created,reference FROM payouts WHERE partner=? ORDER BY id DESC LIMIT 100',(uid,))]})

    async def partners_admin(req):
        require_staff(req,True);now=time.time()
        rows=db.rows("SELECT p.uid,p.code,p.payout_details,u.name,s.role,(SELECT COUNT(*) FROM referrals r WHERE r.partner=p.uid) referrals FROM partners p LEFT JOIN users u ON u.id=p.uid LEFT JOIN staff s ON s.uid=p.uid ORDER BY p.created")
        return web.json_response({'terms':partner_terms(),'partners':[{**dict(r),'active':r['role']=='partner','totals':partner_totals(r['uid'],now)} for r in rows],
            'payouts':[dict(r) for r in db.rows('SELECT y.*,u.name FROM payouts y LEFT JOIN users u ON u.id=y.partner ORDER BY y.id DESC LIMIT 50')]})

    async def partner_settings(req):
        require_staff(req,True);d=await body(req)
        percent=num(d,'percent',0,50);hold=num(d,'hold_days',0,90,True)
        db.set_setting('partner_percent','' if percent==0 else '%g'%percent);db.set_setting('partner_hold_days',str(hold))
        db.log(req['uid'],'partner_settings')
        return web.json_response({'ok':True})

    async def payout(req):
        """Records a payout the owner already made outside the app. Covers all available, unpaid commissions."""
        require_staff(req,True);d=await body(req);pid=num(d,'partner',1,10**16,True);now=time.time()
        currency=text(d,'currency',3).upper();reference=text(d,'reference',200)
        with db.db:
            rows=db.db.execute('SELECT id,amount FROM commissions WHERE partner=? AND currency=? AND payout_id IS NULL AND available_at<=?',(pid,currency,now)).fetchall()
            total=sum(r['amount'] for r in rows)
            if total<=0:fail('Нет доступных начислений для выплаты',409)
            if 'expected' in d and num(d,'expected',0,10**12,True)!=total:fail('Сумма изменилась. Обновите страницу и проверьте ещё раз.',409)
            pay=db.db.execute('INSERT INTO payouts(partner,amount,currency,created,admin,reference) VALUES(?,?,?,?,?,?)',(pid,total,currency,now,req['uid'],reference)).lastrowid
            db.db.execute(f"UPDATE commissions SET payout_id=? WHERE id IN ({','.join('?'*len(rows))})",(pay,*[r['id'] for r in rows]))
            db.db.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',(req['uid'],'payout',pid,now))
        db.enqueue(pid,now,f'Выплата партнёру отмечена: {total/100:.2f} {currency}. Подробности — в разделе «Партнёрам».')
        return web.json_response({'id':pay,'amount':total})

    async def document(req):
        if req.method=='GET':
            did=int(req.match_info['id']);rows=db.rows('SELECT * FROM documents WHERE id=?',(did,))
            if not rows or not allowed(req['uid'],rows[0]['uid'],True):fail('Документ недоступен',403)
            db.log(req['uid'],'document_read',rows[0]['uid'])
            return web.Response(body=rows[0]['content'],content_type='application/pdf',headers={'Content-Disposition':'attachment; filename="report.pdf"'})
        if public_demo:fail('Загрузка личных документов отключена в публичном демо',403)
        require_staff(req);d=await body(req);uid=num(d,'uid',1,10**16,True)
        if req['role']!='doctor' or not allowed(req['uid'],uid,True):fail('Документ может добавить назначенный доктор',403)
        title=text(d,'title',150)
        try:content=base64.b64decode(text(d,'content',7*1024**2),validate=True)
        except ValueError:fail('Неверный файл')
        if len(content)>5*1024**2 or not content.startswith(b'%PDF-'):fail('Нужен PDF до 5 МБ')
        db.run('INSERT INTO documents(uid,author,title,filename,created,content) VALUES(?,?,?,?,?,?)',(uid,req['uid'],title,'report.pdf',time.time(),content))
        db.enqueue(uid,time.time(),'В вашем личном кабинете появилось новое заключение.')
        db.log(req['uid'],'document_upload',uid)
        return web.json_response({'ok':True})

    async def notify(req):
        require_staff(req,True);d=await body(req);uid=num(d,'uid',1,10**16,True)
        if not db.user(uid):fail('Участница не найдена')
        due=num(d,'due',time.time()-60,time.time()+366*86400)
        db.enqueue(uid,due,text(d,'body',3000))
        db.log(req['uid'],'notification',uid)
        return web.json_response({'ok':True})

    async def export(req):
        require_staff(req,True);out=io.StringIO();w=csv.writer(out,delimiter=';')
        w.writerow(['Telegram ID','Имя','Программа','Доступ до (UTC)'])
        for u in db.rows('SELECT id,name,program,until FROM users'):
            clean=lambda v: "'"+str(v) if str(v).startswith(('=','+','-','@','\t','\r','\n')) else str(v)
            w.writerow([u['id'],clean(u['name']),clean(u['program']),time.strftime('%Y-%m-%d',time.gmtime(u['until'])) if u['until'] else ''])
        db.log(req['uid'],'export')
        return web.Response(body=('\ufeff'+out.getvalue()).encode(),content_type='text/csv',headers={'Content-Disposition':'attachment; filename="members.csv"'})

    async def logout(req):
        db.run('DELETE FROM sessions WHERE hash=?',(digest(req.headers['Authorization'].removeprefix('Bearer ')),))
        return web.json_response({'ok':True})

    async def index(req):return web.FileResponse(ROOT/'web'/'index.html')
    app.router.add_get('/',index)
    app.router.add_static('/assets/',ROOT/'web',show_index=False)
    for path,handler in [('order-queue',order_queue),('bootstrap',bootstrap),('me',me),('staff',staff_data),('export',export)]:app.router.add_get('/api/'+path,handler)
    for path,handler in [('offers',offers),('orders',order_create),('receipts',receipt_upload),('order-decision',order_decide),('food',food),('activity',activity),('login',login),('profile',profile),('measurements',measure),('complete',complete),('checkin',checkin),('member',member_action),('material',material),('staff-role',staff_role),('documents',document),('notify',notify),('logout',logout),('reaction',reaction),('booking',booking),('slots',slots),('settings',settings),('partner',partner),('partner-settings',partner_settings),('payout',payout),('menu-request',menu_request),('consent',consent),('account-delete',account_delete)]:app.router.add_post('/api/'+path,handler)
    app.router.add_get('/api/partner',partner);app.router.add_get('/api/partners',partners_admin)
    app.router.add_get('/api/questions',questions);app.router.add_post('/api/questions',questions)
    app.router.add_post('/api/streams',streams);app.router.add_post('/api/events',events)
    app.router.add_get('/api/community',community_admin);app.router.add_post('/api/community',community_admin)
    app.router.add_post('/api/lesson-video',lesson_video_upload);app.router.add_post('/api/lesson-video-delete',lesson_video_delete)
    app.router.add_get('/api/materials/{id:\\d+}/video-link',lesson_link);app.router.add_get('/media/lesson/{id:\\d+}',media_lesson)
    app.router.add_post('/api/watch',watch);app.router.add_get('/api/analytics',analytics)
    app.router.add_post('/api/video-reports',video_upload);app.router.add_post('/api/video-review',video_review);app.router.add_post('/api/video-delete',video_delete)
    app.router.add_get('/api/video-reports/{id:\\d+}/link',video_link);app.router.add_get('/media/video/{id:\\d+}',media_video)
    app.router.add_get('/api/documents/{id:\\d+}',document)
    app.router.add_get('/api/receipts/{id:\\d+}',receipt_download)

    def notify_event(eid,kind):
        """Cancellation or a new recording reaches everyone who could see the event; one message per person and kind."""
        e=db.rows('SELECT * FROM events WHERE id=?',(eid,))[0];now=time.time()
        text_={'cancelled':f"Эфир «{e['title']}» ({local_time(e['starts'])}) отменён.",
               'recording':f"Запись эфира «{e['title']}» доступна в разделе «План» → «Эфиры»."}[kind]
        for m in db.event_audience(e,now):db.enqueue(m,now,text_,f'event:{eid}:{kind}:{m}')

    # Client revision 12.2026: AI food diary, menus, steps, live events (revision_api.py).
    app['ai']=ai_mod.provider_from_config(config) if not (demo and not config.get('anthropic_api_key')) else None
    revision_api.register(app,SimpleNamespace(db=db,body=body,fail=fail,num=num,text=text,diary_day=diary_day,
        require_consent=require_consent,require_staff=require_staff,allowed=allowed,config=config,demo=demo,
        public_demo=public_demo,notify_event=notify_event))
    async def backups(app):
        while True:
            if ws:  # public demo: no backups of visitors' throwaway data; expired workspaces are deleted whole
                ws.sweep()
                await asyncio.sleep(600);continue
            db.backup(Path(db_path).parent/'backups' if db_path else HOME/'data'/'backups',
                      keep_days=int(config.get('backup_keep_days',30)),external=config.get('backup_dir') or None,
                      uploads=data_dir()/'uploads')  # videos and uploaded files too
            db.purge_videos(video_dir(),RETENTION)
            db.purge_receipts(int(config.get('receipt_retention_days',0)))
            await asyncio.sleep(86400)
    async def lifecycle(app):
        task=asyncio.create_task(backups(app))
        yield
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass
        if ws:ws.close()
        else:db.db.close()
    app.cleanup_ctx.append(lifecycle)
    return app


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--demo',action='store_true');p.add_argument('--public-demo-url');p.add_argument('--port',type=int,default=8780);p.add_argument('--host',default='127.0.0.1');args=p.parse_args()
    if args.public_demo_url:args.demo=True
    cfg={'demo_clips':True,'demo_examples':True} if args.demo else json.loads((HOME/'config.json').read_text(encoding='utf-8'))
    if args.public_demo_url:  # behind the tunnel: per-visitor login limit; small upload limits for visitors' files
        cfg={'public_url':args.public_demo_url.rstrip('/'),'trust_proxy':True,'video_max_mb':25,'lesson_video_max_mb':60,'video_retention_days':1,'demo_clips':True,'demo_examples':True}
    # The public demo keeps its own folder so visitors' uploads never sit next to the working data.
    path=HOME/'data'/'public-demo'/'shared-preview.sqlite3' if args.public_demo_url else HOME/'data'/('preview.sqlite3' if args.demo else 'fitness.sqlite3')
    path.parent.mkdir(parents=True,exist_ok=True)
    web.run_app(create_app(path,cfg,args.demo,bool(args.public_demo_url)),host=args.host,port=args.port,access_log=None)
