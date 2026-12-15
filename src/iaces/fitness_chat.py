"""Calculate common questions locally, with an optional Gemini fallback."""

from dataclasses import dataclass
import os
import re

import requests

from iaces.api.services import estimate_checkin_calories
from iaces.ml.predict import ModelUnavailableError
from iaces.nutrition import NutritionDataUnavailableError, search_foods
from iaces.workout_energy import ACTIVITY_CALORIE_SOURCE, ACTIVITY_MET_RANGES, MIN_ADULT_REFERENCE_AGE
from iaces.weee_cardio import WEEE_ACTIVITIES, WEEE_SOURCE


COMPENDIUM = "https://pacompendium.com/adult-compendium/"
FREEDOM_LABEL = "https://www.golden-agri.com/product-catalog/food/consumer/india/freedom-refined-sunflower-oil/"
FREEDOM_PACK = "https://consumeraffairs.nic.in/sites/default/files/file-uploads/ctocpas/SUBNFLOWER_OIL.pdf#page=2"
SYSTEM_PROMPT = (
    "You are FitPredict's exercise and meal-estimation assistant. Only answer fitness, exercise "
    "energy, and food calorie or protein questions. Ask for body weight and duration for workout "
    "estimates and for serving size and relevant preparation for foods when missing. Label estimates "
    "and assumptions, distinguish total exercise energy from active energy, and state units. For "
    "mixed meals ask for each missing portion before giving a full-meal total. If a user asks for "
    "a partial estimate, name every excluded item. Distinguish raw and cooked weights and ask about "
    "added oil or sauces when relevant. For unknown branded products ask for the label. "
    "Never invent a label or reference. Do not recommend extreme restriction, compensatory exercise, "
    "medical diagnosis, or personalized calorie targets. Keep replies brief."
)

ACTIVITIES = {
    r"\b(?:run|ran|running|jog|jogged|jogging)\b": ("running", 7.5),
    r"\b(?:walk|walked|walking)\b": ("moderate walking", 3.8),
    r"\b(?:cycle|cycled|cycling|bike|biking|bicycling)\b": ("leisure cycling at about 10–12 mph", 6.8),
    r"\b(?:weight training|strength training|lifting weights)\b": ("general resistance training", 3.5),
    r"\byoga\b": ("Hatha yoga", 2.3),
}
RUNNING_MET = ((4, 6.5), (4.3, 7.8), (5, 8.5), (5.5, 9.0), (6, 9.3), (6.7, 10.5),
               (7, 11), (7.5, 11.8), (8, 12), (8.6, 12.5), (9, 13), (9.3, 14.8),
               (11, 16.8), (12, 18.5), (13, 19.8), (14, 23))
QUANTITY = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(kilograms?|kg|grams?|g|milliliters?|millilitres?|ml|liters?|litres?|l)\b")
WEIGHT = re.compile(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*(?:kg|kilograms?)\b")
BODY_WEIGHT = re.compile(r"\b(?:weigh|weight(?: is)?|at)\s+(-?\d+(?:\.\d+)?)\s*(?:kg|kilograms?)\b")
ELAPSED = re.compile(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*(minutes?|mins?|hours?|hrs?|h)\b")
DISTANCE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(km|kilomet(?:er|re)s?|miles?|mi)\b")
EXERCISE_ENERGY = re.compile(r"\b(?:calories?|kcal|burn(?:ed|t|ing)?)\b")
MEAL_PROMPT = re.compile(
    r"^(?:please\s+)?(?:(?:how (?:much|many)|what (?:is|are)|calculate|estimate|tell me)\s+)?(?:the\s+)?"
    r"(?:calories?|energy|protein|protien|kcal|nutrition)\b[\s,&]+"
    r"(?:(?:calories?|energy|protein|protien|kcal|nutrition|and|how|much|many|are|is)\b[\s,&]+)*"
    r"(?:in|for|of)\s+"
)
MEAL_INTRO = re.compile(r"^(?:(?:for (?:breakfast|lunch|dinner|a snack)[,:]?\s*)|(?:i (?:ate|had|drank|used)\s+))+")
MEAL_TAIL = re.compile(r"[?!]|\s+(?:how (?:much|many)|what (?:are|is)|(?:in|for) (?:my|this) (?:breakfast|lunch|dinner|meal|snack))\b")
MEAL_SEPARATOR = re.compile(r"\s+(?:and|with|plus)\s+|\s*[;+&\n]\s*|,\s*(?=\d)|(?<=\bg),\s*|(?<=\bml),\s*")
FOOD_QUESTION = "What amount did you have for"
WORKOUT_QUESTION = "For that workout, tell me"
CHECKIN_QUESTION = "For the Daily check-in estimate, tell me"
CHECKIN_TYPES = {name.casefold(): name for name in ACTIVITY_MET_RANGES}
CHECKIN_TYPE = re.compile(r"\b(?:" + '|'.join(map(re.escape, CHECKIN_TYPES)) + r"|exercise\s+(?:10|[1-9]))\b")
CALIBRATED_TYPES = {name.casefold(): name for name in WEEE_ACTIVITIES}
ALL_CHECKIN_TYPES = re.compile(CHECKIN_TYPE.pattern + r"|\b(?:" + '|'.join(CALIBRATED_TYPES) + r")\b")
CHECKIN_REQUEST = re.compile(r"\bcheck[\s-]?in\b")
AVERAGE_HEART_RATE = re.compile(r"\b(?:average|avg)\s+(?:workout\s+)?(?:heart rate|bpm|hr|pulse)\s*(?:is|was|of|[:=])?\s*(-?\d+(?:\.\d+)?)\b")
HEART_RATE = re.compile(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*bpm\b|\b(?:heart rate|hr|pulse)\s*(?:is|was|of|[:=])?\s*(-?\d+(?:\.\d+)?)\b")
AGE = re.compile(r"\b(?:age(?:d| is)?|i am|i'm)\s*[:=]?\s*(-?\d+)\b(?!\.\d|\s*(?:kg|bpm|minutes?|mins?|hours?|hrs?|h)\b)|(-?\d+)\s*(?:years?[- ]old|yo)\b")
GENDER = re.compile(r"\b(male|female)\b")
WEIGHT_FIELD = re.compile(r"\b(?:body )?weight\s*(?:is|was|[:=])?\s*(-?\d+(?:\.\d+)?)(?![\d.]|\s*(?:lb|lbs|pounds?|g)\b)")
DURATION_FIELD = re.compile(r"\bduration\s*(?:is|was|[:=])?\s*(-?\d+(?:\.\d+)?)(?![\d.]|\s*(?:s|secs?|seconds?)\b)")


@dataclass(frozen=True)
class Food:
    description: str
    kcal_per_100g: float
    protein_per_100g: float
    reference: str
    grams_per_ml: float | None = None


@dataclass(frozen=True)
class MealItem:
    name: str
    amount: float | None = None
    unit: str = "g"

    def portion(self):
        return f"{self.amount:g} {self.unit}"


FREEDOM_OIL = Food("Freedom Refined Sunflower Oil", 900, 0, FREEDOM_LABEL, 0.91)
COOKED_RICE = Food("plain cooked white rice", 130, 2.69, "https://fdc.nal.usda.gov/food-details/168878/nutrients")
COOKED_CHICKEN = Food("roasted skinless chicken breast", 165, 31.02,
                      "https://fdc.nal.usda.gov/food-details/171477/nutrients")


def workout_activities(question):
    return [activity for pattern, activity in ACTIVITIES.items() if re.search(pattern, question)]


def exercise_answer(question, weight):
    activities = workout_activities(question)
    if not activities or not (EXERCISE_ENERGY.search(question) or ELAPSED.search(question) or DISTANCE.search(question)):
        return None
    if len(activities) > 1:
        return "Give me the duration for each activity in a separate question so I can estimate each one."
    elapsed = list(ELAPSED.finditer(question))
    if elapsed and weight is None:
        return f"{WORKOUT_QUESTION} your **body weight in kg**."
    if not elapsed:
        needed = "your **body weight in kg** and **duration**" if weight is None else "your **duration**"
        return f"{WORKOUT_QUESTION} {needed}."
    if len(elapsed) > 2 or (len(elapsed) == 2 and elapsed[0][2][0] == elapsed[1][2][0]):
        return "Give me one workout duration, such as 30 minutes or 1 hour 15 minutes."
    minutes = sum(float(item[1]) * (60 if item[2].startswith('h') else 1) for item in elapsed)
    if not 0 < minutes <= 720 or not 20 <= weight <= 350:
        return "Enter a body weight from 20 to 350 kg and an exercise duration of up to 12 hours."
    label, met = activities[0]
    distance = DISTANCE.search(question)
    if label == "running" and distance:
        miles = float(distance[1]) * (0.621371 if distance[2].startswith('k') else 1)
        speed = miles * 60 / minutes
        if not 2.6 <= speed <= 14:
            return "Check that the running distance and duration are correct. This calculator covers speeds from about 4 to 23 km/h."
        met = 3.3 if speed < 4 else next(value for threshold, value in reversed(RUNNING_MET) if speed >= threshold)
        label = f"level running at {speed * 1.609344:.1f} km/h"
    elif label == "running":
        label = "general jogging at a self-selected pace"
    gross = met * 3.5 * weight * minutes / 200
    active = (met - 1) * 3.5 * weight * minutes / 200
    return (f"At **{weight:g} kg**, {minutes:g} minutes of {label} uses about **{active:.0f} active kcal** "
            f"or **{gross:.0f} total kcal** including energy you would use at rest. "
            f"[Adult Compendium of Physical Activities]({COMPENDIUM})")


def reference_food(name):
    if re.fullmatch(r"freedom\s+(?:(?:refined\s+)?sunflower\s+)?(?:oil|oli)", name):
        return FREEDOM_OIL
    if re.fullmatch(r"(?:(?:plain|cooked|white) )*rice(?: cooked)?", name):
        return COOKED_RICE
    if re.fullmatch(r"(?:(?:plain|cooked|roasted|skinless) )*chicken(?: breast)?(?: cooked| roasted)?", name):
        return COOKED_CHICKEN


def match_food(name):
    reference = reference_food(name)
    if reference is not None:
        return reference
    try:
        exact = [item for item in search_foods(name) if item["description"].casefold() == name]
    except NutritionDataUnavailableError:
        return None
    if len(exact) != 1:
        return None
    item = exact[0]
    return Food(item["description"], item["calories_kcal_per_100g"], item["protein_g_per_100g"],
                f"https://fdc.nal.usda.gov/food-details/{item['fdc_id']}/nutrients")


def parse_portion(quantity):
    amount, unit = float(quantity[1]), quantity[2]
    if unit.startswith(('kilogram', 'kg')):
        return amount * 1000, 'g'
    if unit.startswith(('liter', 'litre')) or unit == 'l':
        return amount * 1000, 'mL'
    return amount, 'mL' if unit.startswith('m') else 'g'


def meal_items(question):
    cleaned = MEAL_TAIL.split(MEAL_INTRO.sub('', MEAL_PROMPT.sub('', question)), maxsplit=1)[0]
    cleaned = re.sub(r"\s+(?:calories?|protein|protien|kcal)(?:\s+(?:and\s+)?(?:protein|protien|calories?|kcal))*\s*$", '', cleaned)
    items = []
    for clause in MEAL_SEPARATOR.split(cleaned):
        clause = clause.strip(' ,.')
        if not clause:
            continue
        quantities = list(QUANTITY.finditer(clause))
        if not quantities:
            items.append(MealItem(clause))
            continue
        if len(quantities) != 1:
            return []
        quantity = quantities[0]
        before = clause[:quantity.start()].strip(' ,:(')
        after = re.sub(r"^\s*of\b", '', clause[quantity.end():]).strip(' ,:)')
        if before and after:
            return []
        items.append(MealItem(before or after, *parse_portion(quantity)))
    return items


def food_answer(items, use_gemini):
    missing = [item for item in items if item.amount is None]
    if missing:
        names = ', '.join(f"**{item.name}**" for item in missing)
        return f"{FOOD_QUESTION} {names}? Include a serving size for each item so I can estimate the whole meal."
    if any(not item.name for item in items):
        return "Which food goes with that amount? Include the food name and how it was prepared."
    rows, notes = [], []
    cooked_reference = False
    kcal_total = protein_total = 0.0
    for item in items:
        food = match_food(item.name)
        if food is None:
            return None if use_gemini else (
                f"I couldn’t match **{item.name}** to a local food entry. Give the exact food or brand and preparation. "
                "For a packaged food, use its label for product-specific values."
            )
        if not 0 < item.amount <= 5000:
            return "Enter a positive serving size of up to 5,000 g or mL."
        if item.unit == 'mL' and food.grams_per_ml is None:
            return f"{FOOD_QUESTION} **{food.description}** in grams? This food's reference values use weight."
        grams = item.amount * food.grams_per_ml if item.unit == 'mL' else item.amount
        kcal = grams * food.kcal_per_100g / 100
        protein = grams * food.protein_per_100g / 100
        kcal_total += kcal
        protein_total += protein
        rows.append(f"- {item.portion()} {food.description} — **{kcal:.1f} kcal**, **{protein:.1f} g protein**. [Source]({food.reference})")
        if item.unit == 'mL' and food == FREEDOM_OIL and not notes:
            notes.append(f"Estimated from 910 g per litre. [Pack weight]({FREEDOM_PACK})")
        cooked_reference |= food in (COOKED_RICE, COOKED_CHICKEN)
    if len(rows) > 1:
        rows.append(f"\n**Total: {kcal_total:.1f} kcal and {protein_total:.1f} g protein.**")
    if cooked_reference:
        notes.append("Estimates assume cooked weights and exclude added oil or sauces.")
    return "\n".join(rows + (["", *notes] if notes else []))


def gemini_answer(messages):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return "Gemini is unavailable until the server is configured with a Gemini API key."
    model = os.getenv("IACES_GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        return "The configured Gemini model name is invalid."
    try:
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key}, timeout=(5, 25),
            json={"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                  "contents": [{"role": message["role"], "parts": [{"text": message["text"]}]} for message in messages],
                  "generationConfig": {"maxOutputTokens": 1200}},
        )
        response.raise_for_status()
        payload = response.json()
        parts = payload["candidates"][0]["content"]["parts"]
        answer = "\n".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
        return answer or "Gemini didn’t return an answer. Try rephrasing the question."
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return "Gemini could not answer right now. The built-in calculators are still available."


def clarify_meal(messages, items):
    if len(messages) < 3 or not messages[-2]['text'].startswith(FOOD_QUESTION) or len(items) != 1:
        return items
    previous = meal_items(messages[-3]['text'].casefold())
    incomplete = [i for i, item in enumerate(previous)
                  if item.amount is None or (item.unit == 'mL' and (food := match_food(item.name)) and food.grams_per_ml is None)]
    reply = items[0]
    if len(incomplete) != 1 or reply.amount is None:
        return items
    index = incomplete[0]
    name = previous[index].name
    previous_food = reference_food(name)
    if reply.name and reply.name != name and (previous_food is None or previous_food != reference_food(reply.name)):
        return items
    previous[index] = MealItem(reply.name or name, reply.amount, reply.unit)
    return previous


def workout_question(messages):
    question = messages[-1]['text'].casefold()
    if workout_activities(question) or not (WEIGHT.search(question) or ELAPSED.search(question) or DISTANCE.search(question)):
        return question
    if len(messages) < 3 or not messages[-2]['text'].startswith(WORKOUT_QUESTION):
        return question
    for index in range(len(messages) - 3, -1, -2):
        prior = messages[index]['text'].casefold()
        question = f"{prior}, {question}"
        if workout_activities(prior) or index == 0 or not messages[index - 1]['text'].startswith(WORKOUT_QUESTION):
            break
    return question


def checkin_turns(messages):
    """Read only the turns in the current check-in calculation."""
    latest = messages[-1]['text'].casefold()
    turns = [latest]
    for index in range(len(messages) - 2, 0, -2):
        prompt = messages[index]['text']
        if not prompt.startswith(CHECKIN_QUESTION):
            break
        reply = turns[-1]
        if 'age in years' in prompt and re.fullmatch(r'-?\d+', reply.rstrip('.')):
            turns[-1] = 'age ' + reply.rstrip('.')
        elif not ALL_CHECKIN_TYPES.search(reply) and (MEAL_INTRO.match(reply) or MEAL_PROMPT.match(reply) or workout_activities(reply)):
            break
        elif not any(pattern.search(turns[-1]) for pattern in (
            ALL_CHECKIN_TYPES, AGE, GENDER, WEIGHT, WEIGHT_FIELD, ELAPSED, DURATION_FIELD, HEART_RATE,
        )):
            break
        turns.append(messages[index - 1]['text'].casefold())
    return turns


def first_match(turns, *patterns):
    for turn in turns:
        for pattern in patterns:
            if match := pattern.search(turn):
                return next(group for group in match.groups() if group is not None)
    return None


def checkin_answer(messages, weight, age, gender):
    turns = checkin_turns(messages)
    type_pattern = ALL_CHECKIN_TYPES if any(CHECKIN_REQUEST.search(turn) for turn in turns) else CHECKIN_TYPE
    type_turn = next((turn for turn in turns if type_pattern.search(turn)), None)
    if type_turn is None or not (len(turns) > 1 or EXERCISE_ENERGY.search(type_turn)
                                 or ELAPSED.search(type_turn) or HEART_RATE.search(type_turn)):
        return None
    if QUANTITY.search(turns[0]) and re.search(r"\b(?:ate|drank|breakfast|lunch|dinner|meal)\b", turns[0]):
        return 'Ask about the workout and the meal separately so I can account for each quantity.'
    types = {' '.join(value.split()) for value in type_pattern.findall(type_turn)}
    if len(types) > 1:
        return 'Give me one workout type at a time for the Daily check-in estimate.'
    token = types.pop()
    workout_type = CALIBRATED_TYPES.get(token, CHECKIN_TYPES.get(token, token.capitalize()))
    # A complete new request with a different workout does not inherit a previous session's details.
    context = []
    for turn in turns:
        found = type_pattern.search(turn)
        if found and ' '.join(found[0].split()) != token:
            break
        context.append(turn)
    weight_text = first_match(context, BODY_WEIGHT, WEIGHT, WEIGHT_FIELD)
    heart_text = first_match(context, AVERAGE_HEART_RATE, HEART_RATE)
    age_text = first_match(context, AGE)
    sex_text = first_match(context, GENDER)
    weight = float(weight_text) if weight_text is not None else weight
    heart_rate = float(heart_text) if heart_text is not None else None
    age = int(age_text) if age_text is not None else age
    gender = sex_text or gender
    duration = next((turn for turn in context if ELAPSED.search(turn) or DURATION_FIELD.search(turn)), '')
    elapsed = list(ELAPSED.finditer(duration))
    if len(elapsed) > 2 or (len(elapsed) == 2 and elapsed[0][2][0] == elapsed[1][2][0]):
        return f'{CHECKIN_QUESTION} one session duration, such as 45 minutes or 1 hour 15 minutes.'
    minutes = None
    if elapsed:
        minutes = sum(float(item[1]) * (60 if item[2].startswith('h') else 1) for item in elapsed)
    elif match := DURATION_FIELD.search(duration):
        minutes = float(match[1])
    needed = []
    for value, low, high, label in (
        (weight, 20, 350, 'body weight in kg (20–350)'),
        (heart_rate, 30, 240, 'average workout heart rate in bpm (30–240)'),
        (minutes, 1, 300, 'duration in minutes (1–300)'),
        (age, 10, 100, 'age in years (10–100)'),
    ):
        if value is None or not low <= value <= high:
            needed.append(f'**{label}**')
    if age is not None and 10 <= age < MIN_ADULT_REFERENCE_AGE and gender is None:
        needed.append('**female or male** for the earlier model')
    if needed:
        return f"{CHECKIN_QUESTION} your {', '.join(needed)}."
    try:
        estimate = estimate_checkin_calories(workout_type=workout_type, weight_kg=weight, heart_rate_bpm=heart_rate,
                                            duration_minutes=minutes, age=age, gender=gender)
    except ModelUnavailableError:
        if age >= MIN_ADULT_REFERENCE_AGE and workout_type in WEEE_ACTIVITIES:
            return 'The running and cycling calorie calibration is unavailable.'
        return 'The earlier check-in model is currently unavailable.'
    except ValueError as exc:
        return str(exc)
    result = (f"The Daily check-in estimate for **{workout_type}** is **{estimate.kcal:,.2f} kcal**. "
              f"That uses {minutes:g} minutes, {weight:g} kg, {heart_rate:g} bpm average, and age {age}.")
    if estimate.source == WEEE_SOURCE:
        result += ' This uses the WEEE calibration and includes resting energy during the workout.'
    elif estimate.source == ACTIVITY_CALORIE_SOURCE:
        result += ' This includes resting energy during the workout.'
        if workout_type not in ACTIVITY_MET_RANGES:
            result += ' This unnamed code uses a general conditioning range.'
    else:
        result += f' The earlier check-in model used {", ".join(estimate.inputs)}.'
    return result


def answer_question(messages, weight=None, *, age=None, gender=None, use_gemini=False):
    question = messages[-1]["text"].casefold()
    if result := checkin_answer(messages, weight, age, gender):
        return result, "local"
    workout = workout_question(messages)
    activities = workout_activities(workout)
    if activities and re.search(r"\b(?:ate|drank|breakfast|lunch|dinner|meal)\b", question) and QUANTITY.search(question):
        return "Ask about the workout and the meal separately so I can account for each quantity.", "local"
    if activities:
        explicit = BODY_WEIGHT.search(workout) or WEIGHT.search(workout)
        if explicit:
            weight = float(explicit[1])
        elif weight is None:
            for message in reversed(messages[:-1]):
                match = BODY_WEIGHT.search(message['text'].casefold()) if message['role'] == 'user' else None
                if match:
                    weight = float(match[1])
                    break
        result = exercise_answer(workout, weight)
        if result:
            return result, "local"
    items = clarify_meal(messages, meal_items(question))
    food_request = MEAL_INTRO.match(question) or (not activities and MEAL_PROMPT.match(question))
    if items and (any(item.amount is not None or reference_food(item.name) for item in items) or food_request):
        result = food_answer(items, use_gemini)
        if result:
            return result, "local"
    elif QUANTITY.search(question) and not activities:
        return "Give each food its own amount and separate items with ‘and’, such as 100 g of rice and 50 g of chicken.", "local"
    if use_gemini:
        return gemini_answer(messages), "gemini"
    return ("Try a workout with your weight and duration, or a food with its quantity and preparation. "
            "For foods or exercises outside the built-in calculator, you can enable Gemini if configured."), "local"
