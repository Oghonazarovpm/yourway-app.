import asyncio
import base64
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode
from aiohttp.test_utils import TestClient, TestServer
from server import create_app
from service import Service


class ProductTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'test.sqlite3'
        self.app=create_app(self.path,{'admin_ids':[9001]},demo=True)
        self.client=TestClient(TestServer(self.app))
        await self.client.start_server()
        self.db=self.app['db']

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def auth(self,role='member'):
        r=await self.client.post('/api/login',json={'demo':role})
        self.assertEqual(r.status,200)
        return {'Authorization':'Bearer '+(await r.json())['token']}

    async def test_login_required_and_no_secret_files(self):
        self.assertEqual((await self.client.get('/api/me')).status,401)
        self.assertEqual((await self.client.get('/config.json')).status,404)
        self.assertEqual((await self.client.post('/api/login',json={'demo':'member'},headers={'Origin':'https://evil.example'})).status,403)

    async def test_material_completion_and_expiry(self):
        h=await self.auth();state=await (await self.client.get('/api/me',headers=h)).json()
        current=next(m for m in state['materials'] if m['day']==5)
        locked=next(m for m in state['materials'] if m['day']==6)
        self.assertEqual(locked['body'],'');self.assertTrue(locked['locked'])
        self.assertEqual((await self.client.post('/api/complete',json={'id':locked['id'],'done':True},headers=h)).status,403)
        for _ in range(2):self.assertEqual((await self.client.post('/api/complete',json={'id':current['id'],'done':True},headers=h)).status,200)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM finished')[0]['n'],1)
        self.db.run('UPDATE users SET until=1 WHERE id=1001')
        self.assertEqual((await self.client.post('/api/complete',json={'id':current['id'],'done':True},headers=h)).status,403)

    async def test_measurements_persist_and_validation(self):
        h=await self.auth()
        self.assertEqual((await self.client.post('/api/measurements',json={'weight':68,'waist':77},headers=h)).status,200)
        for weight in ('NaN',-1,999):
            self.assertEqual((await self.client.post('/api/measurements',json={'weight':weight,'waist':77},headers=h)).status,400)
        other=Service(self.path)
        self.assertEqual(other.rows('SELECT weight FROM measurements WHERE uid=1001 ORDER BY id DESC')[0]['weight'],68)
        other.db.close()

    async def test_roles_documents_and_assignment_isolation(self):
        doctor=await self.auth('doctor');trainer=await self.auth('trainer');admin=await self.auth('admin');member=await self.auth()
        payload={'uid':1001,'title':'Test report','content':base64.b64encode(b'%PDF-1.4\nTEST').decode()}
        self.assertEqual((await self.client.post('/api/documents',json=payload,headers=trainer)).status,403)
        self.assertEqual((await self.client.post('/api/documents',json=payload,headers=doctor)).status,200)
        for h,status in ((trainer,403),(admin,403),(doctor,200),(member,200)):
            self.assertEqual((await self.client.get('/api/documents/1',headers=h)).status,status)
        payload['uid']=1002
        self.assertEqual((await self.client.post('/api/documents',json=payload,headers=doctor)).status,403)
        self.assertEqual((await self.client.post('/api/member',json={'uid':1001,'action':'grant','days':30},headers=member)).status,403)
        self.assertEqual((await self.client.post('/api/material',json={},headers=trainer)).status,403)

    async def test_grant_preserves_remaining_days(self):
        h=await self.auth('admin');before=self.db.user(1001)['until']
        r=await self.client.post('/api/member',json={'uid':1001,'action':'grant','days':30},headers=h)
        self.assertEqual(r.status,200)
        self.assertEqual(self.db.user(1001)['until'],before+30*86400)

    async def test_one_use_codes_and_revocable_session(self):
        code=self.db.code(1001)
        r=await self.client.post('/api/login',json={'code':code});self.assertEqual(r.status,200)
        h={'Authorization':'Bearer '+(await r.json())['token']}
        self.assertEqual((await self.client.post('/api/login',json={'code':code})).status,401)
        self.assertEqual((await self.client.post('/api/logout',json={},headers=h)).status,200)
        self.assertEqual((await self.client.get('/api/me',headers=h)).status,401)

    async def test_backup_restore(self):
        folder=Path(self.tmp.name)/'manual-backup';self.db.backup(folder)
        restored=Service(next(folder.glob('*.sqlite3')))
        self.assertEqual(restored.user(1001)['name'],'Амина');restored.db.close()

    async def test_staff_change_invalid_target_is_atomic(self):
        h=await self.auth('admin')
        r=await self.client.post('/api/staff-role',json={'uid':9002,'role':'doctor','members':'999999'},headers=h)
        self.assertEqual(r.status,400)
        self.assertEqual(self.db.rows('SELECT role FROM staff WHERE uid=9002')[0]['role'],'trainer')


class ProductionAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_signed_telegram_data_and_no_demo_backdoor(self):
        with tempfile.TemporaryDirectory() as tmp:
            token='123456:TEST_ONLY_NOT_A_REAL_BOT_TOKEN'
            app=create_app(Path(tmp)/'prod.sqlite3',{'token':token,'admin_ids':[]})
            async with TestClient(TestServer(app)) as c:
                self.assertEqual((await c.post('/api/login',json={'demo':'admin'})).status,401)
                def signed(stamp):
                    data={'auth_date':str(stamp),'user':json.dumps({'id':777,'first_name':'Test'})}
                    check='\n'.join(f'{k}={v}' for k,v in sorted(data.items()))
                    secret=hmac.new(b'WebAppData',token.encode(),hashlib.sha256).digest()
                    data['hash']=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
                    return urlencode(data)
                self.assertEqual((await c.post('/api/login',json={'init_data':signed(int(time.time()))})).status,200)
                self.assertEqual((await c.post('/api/login',json={'init_data':signed(int(time.time())-4000)})).status,401)
                self.assertEqual((await c.post('/api/login',json={'init_data':signed(int(time.time()))+'tamper'})).status,401)


if __name__=='__main__':unittest.main(verbosity=2)


class PublicDemoTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_demo_separated_and_upload_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=create_app(Path(tmp)/'shared.sqlite3',{'public_url':'https://demo.example','cookie_secure':False},demo=True,public_demo=True)  # test server is plain http
            async with TestClient(TestServer(app)) as c:
                boot=await (await c.get('/api/bootstrap')).json()
                self.assertTrue(boot['public_demo'])
                r=await c.post('/api/login',json={'demo':'doctor'},headers={'Origin':'https://demo.example'})
                self.assertEqual(r.status,200)
                token=(await r.json())['token']
                r=await c.post('/api/documents',json={},headers={'Authorization':'Bearer '+token,'Origin':'https://demo.example'})
                self.assertEqual(r.status,403)
                self.assertEqual((await c.post('/api/login',json={'demo':'admin'},headers={'Origin':'https://wrong.example'})).status,403)
