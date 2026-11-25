"""Access to the Telegram community (group or channel) by subscription.

The bot must be an administrator of the chat with rights to invite and ban users.
Flow: one invite link with join requests -> the bot approves only members with active access
(grace period included) -> a periodic sweep removes those whose access ended. Only people admitted
by the bot are managed; staff and admins are never removed. Telegram errors are stored for the admin.
"""
import time
from aiogram.exceptions import TelegramAPIError

STATUS_TEXT = {'member': 'В сообществе', 'declined': 'Заявка отклонена', 'removed': 'Удалена по окончании доступа',
               'left': 'Вышла сама', 'remove_requested': 'Будет удалена'}


def record(db, uid, status, note=''):
    db.run('INSERT INTO community(uid,status,updated,note) VALUES(?,?,?,?) ON CONFLICT(uid) DO UPDATE SET status=excluded.status,updated=excluded.updated,note=excluded.note',
           (uid, status, time.time(), note))


def is_staff(db, uid, admins):
    return uid in admins or bool(db.rows('SELECT 1 FROM staff WHERE uid=?', (uid,)))


def eligible(db, uid, admins):
    if is_staff(db, uid, admins):
        return True, ''
    if not db.rows('SELECT 1 FROM account WHERE uid=? AND consent IS NOT NULL', (uid,)):
        return False, 'Сначала заполните анкету в приложении Your Way.'
    if not db.active(uid):
        return False, 'Сообщество доступно участницам с активной подпиской. Продлить можно в приложении: Профиль → Подписка.'
    return True, ''


def error(db, text):
    db.set_setting('community_error', f"{time.strftime('%d.%m %H:%M')} · {text}"[:300])


async def ensure_link(bot, db, chat_id):
    """Create (or recreate on admin request) the join-request link that the app shows to active members."""
    if db.setting('community_link') and db.setting('community_link_reset') != '1':
        return db.setting('community_link')
    old = db.setting('community_link')
    try:
        link = await bot.create_chat_invite_link(chat_id, name='Your Way · через приложение', creates_join_request=True)
        if old:
            try:
                await bot.revoke_chat_invite_link(chat_id, old)
            except TelegramAPIError:
                pass
    except TelegramAPIError as e:
        error(db, 'Не удалось создать ссылку: бот должен быть администратором с правом приглашать. ' + str(e)[:120])
        return None
    db.set_setting('community_link', link.invite_link); db.set_setting('community_link_reset', '0'); db.set_setting('community_error', '')
    return link.invite_link


async def on_join_request(bot, db, req, chat_id, admins):
    if req.chat.id != chat_id:
        return
    uid = req.from_user.id
    db.register(uid, (req.from_user.full_name or '')[:150])
    ok, reason = eligible(db, uid, admins)
    try:
        if ok:
            await bot.approve_chat_join_request(chat_id, uid)
            record(db, uid, 'member')
        else:
            await bot.decline_chat_join_request(chat_id, uid)
            record(db, uid, 'declined', reason)
            try:  # the bot may write to a requester for a few minutes after the request
                await bot.send_message(req.user_chat_id, reason)
            except TelegramAPIError:
                pass
    except TelegramAPIError as e:
        error(db, 'Не удалось обработать заявку: ' + str(e)[:150])


def on_member_update(db, upd, chat_id):
    """Track voluntary leaving; our own removals are already recorded by the sweep."""
    if upd.chat.id != chat_id:
        return
    uid = upd.new_chat_member.user.id
    status = upd.new_chat_member.status
    row = db.rows('SELECT status FROM community WHERE uid=?', (uid,))
    if status == 'left' and row and row[0]['status'] == 'member':
        record(db, uid, 'left')
    elif status == 'member' and not row:
        # Joined through another link: note it, but the sweep manages only bot-admitted members.
        record(db, uid, 'external', 'Вступила не через приложение')


async def sweep(bot, db, chat_id, admins, now=None):
    """Remove admitted members whose access (including grace) ended, and those the admin asked to remove."""
    now = time.time() if now is None else now
    removed = 0
    for r in db.rows("SELECT uid,status FROM community WHERE status IN ('member','remove_requested')"):
        uid = r['uid']
        if r['status'] == 'member' and (is_staff(db, uid, admins) or db.active(uid, now)):
            continue
        if r['status'] == 'remove_requested' and is_staff(db, uid, admins):
            record(db, uid, 'member', 'Сотрудника не удаляем'); continue
        try:
            await bot.ban_chat_member(chat_id, uid, until_date=int(now) + 60)
            await bot.unban_chat_member(chat_id, uid, only_if_banned=True)  # removal, not a permanent ban
        except TelegramAPIError as e:
            error(db, f'Не удалось удалить участницу {uid}: бот должен иметь право банить. ' + str(e)[:100])
            continue
        by_admin = r['status'] == 'remove_requested'
        record(db, uid, 'removed', 'По решению администратора' if by_admin else 'Доступ закончился')
        db.enqueue(uid, now, 'Доступ к сообществу Your Way закрыт администратором. Если это ошибка, напишите команде.' if by_admin else
                   'Доступ к сообществу Your Way закрыт, потому что подписка закончилась. После продления можно вступить снова — ссылка в приложении.',
                   f'community-removed:{uid}:{int(now // 86400)}')
        removed += 1
    return removed
