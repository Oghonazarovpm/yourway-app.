"""AI for the food diary, step screenshots and personal menus — server side only.

The provider is Claude (Anthropic API, text + images). The key lives only in config.json (`anthropic_api_key`) or in the
server's environment (ANTHROPIC_API_KEY); it never reaches the browser. Without a key `provider_from_config` returns None
and the app shows «ИИ не подключён» — no invented numbers are ever shown.

Every result is an estimate: the app marks it as such, shows it for correction before saving and asks for clarification
when a portion cannot be judged. Menus use only norms and restrictions that a specialist entered; no medical diets.
"""
import base64
import json
import os

MODEL = 'claude-opus-5-5'

FOOD_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'items', 'questions', 'note'],
    'properties': {
        'status': {'type': 'string', 'enum': ['ok', 'needs_clarification', 'not_food']},
        'items': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False,
            'required': ['name', 'grams', 'grams_known', 'calories', 'protein', 'fat', 'carbs', 'confidence'],
            'properties': {
                'name': {'type': 'string'}, 'grams': {'type': 'number'}, 'grams_known': {'type': 'boolean'},
                'calories': {'type': 'number'}, 'protein': {'type': 'number'}, 'fat': {'type': 'number'}, 'carbs': {'type': 'number'},
                'confidence': {'type': 'string', 'enum': ['high', 'medium', 'low']}}}},
        'questions': {'type': 'array', 'items': {'type': 'string'}},
        'note': {'type': 'string'}}}

STEPS_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'steps', 'date', 'source_app', 'note'],
    'properties': {
        'status': {'type': 'string', 'enum': ['ok', 'unreadable', 'several_days']},
        'steps': {'type': 'integer'}, 'date': {'type': 'string'}, 'source_app': {'type': 'string'}, 'note': {'type': 'string'}}}

MEAL = {
    'type': 'object', 'additionalProperties': False,
    'required': ['meal', 'name', 'ingredients', 'method', 'calories', 'protein', 'fat', 'carbs'],
    'properties': {
        'meal': {'type': 'string', 'enum': ['breakfast', 'lunch', 'dinner', 'snack']},
        'name': {'type': 'string'},
        'ingredients': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['name', 'grams'],
                                                   'properties': {'name': {'type': 'string'}, 'grams': {'type': 'number'}}}},
        'method': {'type': 'string'}, 'calories': {'type': 'number'}, 'protein': {'type': 'number'},
        'fat': {'type': 'number'}, 'carbs': {'type': 'number'}}}

MENU_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['days', 'shopping_list', 'note'],
    'properties': {
        'days': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['day', 'meals'],
                                            'properties': {'day': {'type': 'integer'}, 'meals': {'type': 'array', 'items': MEAL}}}},
        'shopping_list': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['name', 'grams'],
                                                     'properties': {'name': {'type': 'string'}, 'grams': {'type': 'number'}}}},
        'note': {'type': 'string'}}}

FOOD_SYSTEM = (
    'Ты помогаешь вести дневник питания в фитнес-приложении для женщин. По описанию или фото определи продукты, '
    'вероятный вес каждой порции в граммах и оцени калории, белки, жиры и углеводы по справочным значениям. '
    'Это оценка, а не точный расчёт: не придумывай точность, которой нет. Если вес порции нельзя разумно оценить '
    '(не видно размера тарелки, неясно количество, «немного», «тарелка супа» без уточнений), поставь grams_known=false, '
    'дай наиболее вероятную оценку и задай короткий уточняющий вопрос в questions, статус needs_clarification. '
    'Если на фото нет еды — статус not_food и пустой список. Названия продуктов и вопросы — по-русски. '
    'Не давай медицинских советов и не комментируй вес или фигуру.')

STEPS_SYSTEM = (
    'Перед тобой скриншот приложения здоровья или шагомера (Apple Health, Google Fit, Samsung Health, Mi Fit и т. п.). '
    'Найди общее число шагов за один день и дату этого дня. Дату верни в формате ГГГГ-ММ-ДД, если она видна, иначе пустую строку. '
    'Если на экране несколько дней (неделя, график) — статус several_days и шаги 0. Если число шагов не читается — '
    'статус unreadable и шаги 0. Ничего не угадывай: только то, что написано на экране.')

MENU_SYSTEM = (
    'Ты составляешь меню для участницы фитнес-программы по принципу гарвардской тарелки: половина тарелки — овощи и фрукты, '
    'четверть — цельные злаки, четверть — белок, полезные жиры в умеренном количестве, вода вместо сладких напитков. '
    'Норма калорий и БЖУ, ограничения и противопоказания задаются ТОЛЬКО специалистом и приходят во входных данных — '
    'строго держись их и не меняй. Учитывай аллергии и нелюбимые продукты: никогда их не используй. '
    'Не составляй лечебных диет и не давай медицинских рекомендаций; если ограничения требуют лечебного питания, '
    'составь обычное сбалансированное меню в рамках указанных запретов и напиши в note, что меню нужно согласовать со специалистом. '
    'Для каждого блюда: состав с граммовкой, короткий способ приготовления, калории и БЖУ (оценка по справочным значениям). '
    'Блюда простые, из доступных продуктов, без повторов одного блюда чаще двух раз в неделю. Всё по-русски. '
    'Список покупок — суммарно на весь период, в граммах.')


class AIUnavailable(Exception):
    pass


class ClaudeProvider:
    """Anthropic API through the official SDK (async). Structured output keeps the reply machine-checkable."""

    def __init__(self, api_key, model=MODEL):
        import anthropic  # imported lazily: the app runs without the SDK when AI is not configured
        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model

    async def _json(self, system, content, schema, max_tokens=16000):
        a = self._anthropic
        try:
            # Server-side fallback: if Claude declines on a safety category, the API retries on a fallback model.
            # Streamed: the SDK refuses long answers (a week's menu) as one blocking request.
            async with self.client.beta.messages.stream(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{'role': 'user', 'content': content}],
                output_config={'effort': 'medium', 'format': {'type': 'json_schema', 'schema': schema}},
                betas=['server-side-fallback-2026-07-01'], fallbacks='default') as stream:
                response = await stream.get_final_message()
        except a.AuthenticationError as e:
            raise AIUnavailable('Ключ ИИ не принят. Проверьте anthropic_api_key в настройках сервера.') from e
        except a.RateLimitError as e:
            raise AIUnavailable('ИИ сейчас перегружен. Попробуйте через минуту.') from e
        except a.APIStatusError as e:
            raise AIUnavailable('ИИ временно недоступен. Попробуйте позже или внесите данные вручную.') from e
        except a.APIConnectionError as e:
            raise AIUnavailable('Нет связи с сервисом ИИ. Попробуйте позже или внесите данные вручную.') from e
        if response.stop_reason == 'refusal':
            raise AIUnavailable('ИИ не смог обработать этот запрос. Внесите данные вручную.')
        if response.stop_reason == 'max_tokens':
            raise AIUnavailable('Ответ ИИ получился слишком длинным. Попробуйте меньший период.')
        text = next((b.text for b in response.content if b.type == 'text'), '')
        try:
            return json.loads(text)
        except ValueError as e:
            raise AIUnavailable('ИИ вернул неполный ответ. Попробуйте ещё раз.') from e

    @staticmethod
    def _image(image):
        data, mime = image
        return {'type': 'image', 'source': {'type': 'base64', 'media_type': mime, 'data': base64.standard_b64encode(data).decode()}}

    async def analyze_food(self, text=None, image=None):
        content = []
        if image:
            content.append(self._image(image))
        content.append({'type': 'text', 'text': ('Что на фото? ' if image else '') + (f'Описание участницы: «{text}»' if text else 'Определи блюдо по фото.')})
        return await self._json(FOOD_SYSTEM, content, FOOD_SCHEMA)

    async def read_steps(self, image):
        return await self._json(STEPS_SYSTEM, [self._image(image), {'type': 'text', 'text': 'Сколько шагов и за какую дату?'}], STEPS_SCHEMA, 2000)

    async def make_menu(self, profile, days):
        brief = json.dumps(profile, ensure_ascii=False)
        return await self._json(MENU_SYSTEM, [{'type': 'text', 'text': f'Составь меню на {days} дн. Данные участницы и назначения специалиста: {brief}'}],
                                MENU_SCHEMA, 32000 if days > 1 else 12000)

    async def replace_meal(self, profile, meal, avoid):
        brief = json.dumps({'participant': profile, 'replace': meal, 'not_these': avoid}, ensure_ascii=False)
        result = await self._json(MENU_SYSTEM, [{'type': 'text', 'text': 'Предложи одну замену блюда того же приёма пищи и близкой калорийности: ' + brief}],
                                  {'type': 'object', 'additionalProperties': False, 'required': ['meal'], 'properties': {'meal': MEAL}}, 6000)
        return result['meal']


def provider_from_config(config):
    """None when AI is not configured: the app then says so instead of showing anything made up."""
    if config.get('ai_enabled') is False:
        return None
    key = config.get('anthropic_api_key') or os.environ.get('ANTHROPIC_API_KEY')
    if not key:
        return None
    try:
        return ClaudeProvider(key, config.get('ai_model') or MODEL)
    except ImportError:
        return None


# ---------- checks shared by the endpoints ----------
def clean_items(items):
    """Validates and rounds a list of products (from AI or typed by hand)."""
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        raise ValueError('Добавьте от 1 до 30 продуктов')
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError('Неверный продукт')
        name = str(it.get('name', '')).strip()[:120]
        if not name:
            raise ValueError('У продукта нет названия')
        row = {'name': name}
        for key, hi in (('grams', 5000), ('calories', 10000), ('protein', 2000), ('fat', 2000), ('carbs', 2000)):
            v = it.get(key)
            if v in (None, ''):
                v = 0
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= hi:
                raise ValueError(f'Проверьте «{key}» у продукта «{name}»')
            row[key] = round(float(v), 1)
        out.append(row)
    return out


def totals(items):
    return {k: round(sum(i[k] for i in items), 1) for k in ('calories', 'protein', 'fat', 'carbs')}
