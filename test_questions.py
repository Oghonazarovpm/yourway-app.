"""Questionnaire/survey editor: validation by type, required, snapshots on edit, archive vs delete, ordering, access."""
import unittest
from test_product import ProductTests

BASE = {'name': 'Тест', 'goal': 'Тест', 'start_weight': 60, 'height': 165, 'consent': True}


class QuestionTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def q(self, form):
        return [q for q in (await (await self.client.get('/api/me', headers=await self.auth())).json())['questions'] if q['form'] == form]

    async def save_q(self, admin, **kw):
        r = await self.client.post('/api/questions', json={'action': 'save', **kw}, headers=admin)
        return r.status, (await r.json())

    async def test_intake_answers_validated_and_saved(self):
        h = await self.auth(); intake = await self.q('intake')
        exp, days, wants, note = intake[0], intake[1], intake[2], intake[3]
        bad = [{}, {str(exp['id']): 'Нет такого', str(days['id']): days['options'][0]},
               {str(exp['id']): exp['options'][0], str(days['id']): days['options'][0], str(wants['id']): ['Чужое']}]
        for answers in bad:  # missing required / unknown option / unknown multi option
            self.assertEqual((await self.client.post('/api/profile', json={**BASE, 'answers': answers}, headers=h)).status, 400)
        self.assertEqual(self.db.rows('SELECT name FROM users WHERE id=1001')[0]['name'], 'Амина')  # nothing written on error
        good = {str(exp['id']): exp['options'][0], str(days['id']): days['options'][1], str(wants['id']): wants['options'][:2], str(note['id']): 'Тест: колено'}
        self.assertEqual((await self.client.post('/api/profile', json={**BASE, 'answers': good}, headers=h)).status, 200)
        me = await (await self.client.get('/api/me', headers=h)).json()
        self.assertEqual(me['answers'][str(wants['id'])], wants['options'][:2])
        # Second save replaces, clearing an optional answer removes it.
        good[str(note['id'])] = ''
        await self.client.post('/api/profile', json={**BASE, 'answers': good}, headers=h)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM answers WHERE uid=1001')[0]['n'], 3)
        trainer = await (await self.client.get('/api/staff', headers=await self.auth('trainer'))).json()
        amina = next(m for m in trainer['members'] if m['id'] == 1001)
        self.assertIn({'label': 'Опыт тренировок', 'value': exp['options'][0]}, amina['answers'])

    async def test_checkin_number_and_yesno(self):
        h = await self.auth(); sleep, pain = await self.q('checkin')
        base = {'energy': 3, 'mood': 4, 'note': ''}
        for v in (25, 'abc', True):
            self.assertEqual((await self.client.post('/api/checkin', json={**base, 'answers': {str(sleep['id']): v}}, headers=h)).status, 400)
        self.assertEqual((await self.client.post('/api/checkin', json={**base, 'answers': {str(pain['id']): 'Может быть'}}, headers=h)).status, 400)
        self.assertEqual((await self.client.post('/api/checkin', json={**base, 'answers': {str(sleep['id']): 7.5, str(pain['id']): 'Нет'}}, headers=h)).status, 200)
        self.assertEqual((await self.client.post('/api/checkin', json={**base}, headers=h)).status, 200)  # all optional
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM checkins WHERE uid=1001')[0]['n'], 2)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM answers WHERE checkin_id IS NOT NULL')[0]['n'], 2)

    async def test_editor_snapshot_archive_delete_order(self):
        admin = await self.auth('admin'); h = await self.auth()
        st, res = await self.save_q(admin, form='intake', kind='choice', label='Формат', options=['Дом', 'Зал'], required=False)
        self.assertEqual(st, 200); qid = res['id']
        for bad in [dict(kind='choice', options=['Один']), dict(kind='choice', options=['А', 'А']), dict(kind='number', min=10, max=1), dict(kind='weird')]:
            self.assertEqual((await self.save_q(admin, form='intake', label='x', **bad))[0], 400)
        intake = await self.q('intake'); self.assertEqual(intake[-1]['id'], qid)  # appended at the end
        req = {str(q['id']): q['options'][0] for q in intake if q['required']}
        await self.client.post('/api/profile', json={**BASE, 'answers': {**req, str(qid): 'Дом'}}, headers=h)
        # Rename keeps the old wording in stored answers; type change is refused once answered.
        self.assertEqual((await self.save_q(admin, id=qid, form='intake', kind='choice', label='Где удобнее', options=['Дом', 'Зал', 'Улица']))[0], 200)
        self.assertEqual(self.db.rows('SELECT label FROM answers WHERE question_id=?', (qid,))[0]['label'], 'Формат')
        self.assertEqual((await self.save_q(admin, id=qid, form='intake', kind='text', label='x'))[0], 409)
        self.assertEqual((await self.client.post('/api/questions', json={'action': 'delete', 'id': qid}, headers=admin)).status, 409)
        self.assertEqual((await self.client.post('/api/questions', json={'action': 'archive', 'id': qid}, headers=admin)).status, 200)
        self.assertNotIn(qid, [q['id'] for q in await self.q('intake')])
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM answers WHERE question_id=?', (qid,))[0]['n'], 1)
        # Archived required question no longer blocks saving.
        await self.client.post('/api/questions', json={'action': 'archive', 'id': intake[0]['id']}, headers=admin)
        self.assertEqual((await self.client.post('/api/profile', json={**BASE, 'answers': {str(intake[1]['id']): intake[1]['options'][0]}}, headers=h)).status, 200)
        # Unanswered question can be deleted; ordering swaps neighbours.
        _, fresh = await self.save_q(admin, form='checkin', kind='text', label='Тест')
        self.assertEqual((await self.client.post('/api/questions', json={'action': 'delete', 'id': fresh['id']}, headers=admin)).status, 200)
        before = [q['id'] for q in await self.q('checkin')]
        await self.client.post('/api/questions', json={'action': 'up', 'id': before[1]}, headers=admin)
        self.assertEqual([q['id'] for q in await self.q('checkin')], [before[1], before[0]])

    async def test_access(self):
        for role in ('member', 'trainer', 'doctor', 'partner'):
            h = await self.auth(role)
            self.assertEqual((await self.client.get('/api/questions', headers=h)).status, 403)
            self.assertEqual((await self.save_q(h, form='intake', kind='text', label='x'))[0], 403)


if __name__ == '__main__':
    unittest.main(verbosity=2)
