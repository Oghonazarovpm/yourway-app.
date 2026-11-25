from test_product import ProductTests

class DiaryTests(ProductTests):
    async def test_diary_persistence_and_owner_isolation(self):
        h=await self.auth()
        r=await self.client.post('/api/food',json={'day':'2026-11-22','description':'Овсяная каша','calories':300,'protein':12,'fat':8,'carbs':40},headers=h)
        self.assertEqual(r.status,200)
        payload=await (await self.client.get('/api/me',headers=h)).json()
        entry=payload['food'][0]
        self.assertEqual(entry['description'],'Овсяная каша')
        other=await self.auth('trainer')
        self.assertEqual((await self.client.get('/api/me',headers=other)).status,200)
        self.assertEqual((await (await self.client.get('/api/me',headers=other)).json())['food'],[])
        self.db.run('INSERT OR REPLACE INTO account(uid,consent) VALUES(9002,1)')
        self.assertEqual((await self.client.post('/api/food',json={'action':'delete','id':entry['id']},headers=other)).status,404)
        self.assertEqual((await self.client.post('/api/food',json={'action':'delete','id':entry['id']},headers=h)).status,200)

    async def test_activity_upsert_validation_and_consent(self):
        h=await self.auth()
        for steps in [6000,7000]:
            self.assertEqual((await self.client.post('/api/activity',json={'day':'2026-11-22','steps':steps},headers=h)).status,200)
        data=await (await self.client.get('/api/me',headers=h)).json()
        self.assertEqual(data['activity'],[{'day':'2026-11-22','steps':7000}])
        for day,steps in [('bad',2),('2026-02-30',5),('2026-11-22',-1),('2026-11-22',1.5)]:
            self.assertEqual((await self.client.post('/api/activity',json={'day':day,'steps':steps},headers=h)).status,400)
        self.db.run('UPDATE account SET consent=NULL WHERE uid=1001')
        self.assertEqual((await self.client.post('/api/activity',json={'day':'2026-11-22','steps':1},headers=h)).status,409)

    async def test_food_rejects_invalid_numbers(self):
        h=await self.auth()
        for value in ['NaN',-10,False,10001]:
            self.assertEqual((await self.client.post('/api/food',json={'day':'2026-11-22','description':'Еда','calories':value},headers=h)).status,400)
