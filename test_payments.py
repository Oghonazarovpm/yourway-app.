import base64
from test_product import ProductTests

class PaymentTests(ProductTests):
    async def new_order(self,h,offer):
        r=await self.client.post('/api/orders',json={'offer_id':offer},headers=h)
        self.assertEqual(r.status,200)
        return (await r.json())['id']

    async def send_receipt(self,h,oid):
        r=await self.client.post('/api/receipts',json={'id':oid,'content':base64.b64encode(b'%PDF-1.4\nDEMO').decode()},headers=h)
        self.assertEqual(r.status,200)

    async def test_combined_renewal_consultation_idempotency(self):
        h=await self.auth();admin=await self.auth('admin')
        before=self.db.user(1001)['until'];oid=await self.new_order(h,1)
        self.assertEqual(await self.new_order(h,1),oid)
        await self.send_receipt(h,oid)
        for _ in range(2):
            self.assertEqual((await self.client.post('/api/order-decision',json={'id':oid,'action':'approve'},headers=admin)).status,200)
        self.assertEqual(self.db.user(1001)['until'],before+30*86400)
        consult=await self.new_order(h,2);await self.send_receipt(h,consult)
        for _ in range(2):await self.client.post('/api/order-decision',json={'id':consult,'action':'approve'},headers=admin)
        self.assertEqual(self.db.user(1001)['until'],before+30*86400)
        self.assertEqual(self.db.rows('SELECT consultations FROM account WHERE uid=1001')[0]['consultations'],1)

    async def test_reject_resubmit_access_and_price_snapshot(self):
        h=await self.auth();admin=await self.auth('admin');trainer=await self.auth('trainer')
        before=self.db.user(1001)['until'];oid=await self.new_order(h,1);await self.send_receipt(h,oid)
        self.assertEqual((await self.client.get('/api/receipts/'+str(oid),headers=h)).status,200)
        self.assertEqual((await self.client.get('/api/receipts/'+str(oid),headers=trainer)).status,403)
        self.assertEqual((await self.client.post('/api/order-decision',json={'id':oid,'action':'approve'},headers=h)).status,403)
        self.assertEqual((await self.client.post('/api/order-decision',json={'id':oid,'action':'reject','note':'Пришлите полный чек'},headers=admin)).status,200)
        self.assertEqual(self.db.user(1001)['until'],before)
        self.assertEqual(await self.new_order(h,1),oid)
        await self.send_receipt(h,oid)
        self.db.run('UPDATE offers SET amount=90000 WHERE id=1')
        self.assertEqual(self.db.rows('SELECT amount FROM orders WHERE id=?',(oid,))[0]['amount'],24900)
        self.assertEqual((await self.client.get('/api/order-queue',headers=h)).status,403)

    async def test_tariff_admin_and_invalid_receipt(self):
        h=await self.auth();admin=await self.auth('admin')
        data={'title':'Новый тариф','kind':'subscription','amount':30000,'currency':'TJS','days':15,'active':True}
        self.assertEqual((await self.client.post('/api/offers',json=data,headers=h)).status,403)
        self.assertEqual((await self.client.post('/api/offers',json=data,headers=admin)).status,200)
        oid=await self.new_order(h,1)
        self.assertEqual((await self.client.post('/api/receipts',json={'id':oid,'content':base64.b64encode(b'<script>bad</script>').decode()},headers=h)).status,400)
