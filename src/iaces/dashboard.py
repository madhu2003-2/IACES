"""IACES tracker UI. Saved records and estimates go through its API."""
from datetime import date, timedelta
from typing import Any

import pandas as pd
import requests
import streamlit as st

from iaces.api_client import read_api_json
from iaces.body_tools_ui import show_body_fat, show_body_fat_progress, show_calorie_details
from iaces.config import PROJECT_ROOT
from iaces.goal_planning import ACTIVITY_LEVELS, MEASUREMENTS
from iaces.tracker_ui import show_saved_meals, show_training
from iaces.weee_cardio import WEEE_DATASET_URL, WEEE_SOURCE
from iaces.workout_energy import ACTIVITY_CALORIE_SOURCE, ACTIVITY_MET_RANGES, MIN_ADULT_REFERENCE_AGE
from iaces.workout_ui import show_monthly_report

ERRORS = (requests.RequestException, RuntimeError, ValueError)
ESTIMATE_METHODS = {'model': 'Earlier model', ACTIVITY_CALORIE_SOURCE: 'Activity and heart rate',
                    WEEE_SOURCE: 'WEEE running and cycling'}
LABELS = {
    'user_name':'Name', 'entry_date':'Date', 'age':'Age', 'gender':'Gender',
    'workout_type':'Workout type', 'workout_duration_minutes':'Workout minutes',
    'heart_rate_bpm':'Heart rate (bpm)', 'weight_kg':'Weight (kg)',
    'calories_burned':'Calories burned (kcal)', 'calorie_source':'Calorie source',
    'start_date':'Start date', 'end_date':'End date', 'goal':'Goal',
    'starting_weight_kg':'Starting weight (kg)', 'target_weight_kg':'Target weight (kg)',
    'height_cm':'Height (cm)', 'food_description':'Food', 'diet_type':'Food type',
    'amount_g':'Amount (g)', 'calories_kcal':'Food calories (kcal)', 'protein_g':'Protein (g)',
    'calories_consumed':'Manually logged calories', 'protein_grams':'Manually logged protein (g)',
    'pushups':'Push-ups', 'situps':'Sit-ups', 'duration_minutes':'Workout minutes',
    'estimated_calories':'Estimated calories (kcal)', 'profile_id':'Profile ID',
    'goal_date':'Saved date', 'saved_at':'Last saved',
}
GOAL_FIELDS = ('goal', 'gender', 'age', 'height_cm', 'starting_weight_kg', 'target_weight_kg',
               'start_date', 'end_date')
PLAN_PERIODS = {'day': 'Per day', 'week': 'Per week', 'month': 'Per 30 days', 'goal': 'Full goal'}
FOOD_VIEWS = ('Daily food log', 'Saved meals')
PLAN_METRICS = {'burn_kcal': 'Total energy used (kcal)', 'intake_kcal': 'Food energy (kcal)',
                'balance_kcal': 'Intake minus burn (kcal)', 'protein_g': 'Protein (g)'}


def api_call(base: str, headers: dict, method: str, route: str, **kwargs) -> dict[str, Any]:
    reply = requests.request(method, base+route, headers=headers, timeout=60, **kwargs)
    result = read_api_json(reply)
    if not reply.ok or not result.get('success'):
        raise RuntimeError(result.get('error') or '; '.join(result.get('errors', [])) or 'IACES could not complete this request.')
    return result


@st.cache_data(ttl=300, max_entries=32, show_spinner=False)
def catalog(base, headers_tuple, route, params_tuple=()):
    return api_call(base, dict(headers_tuple), 'GET', route, params=dict(params_tuple))


def as_date(value, fallback):
    return date.fromisoformat(str(value)[:10]) if value else fallback


def goal_coverage(goal):
    """Return the first and last covered dates from a saved goal."""
    start = as_date(goal.get('start_date'), None)
    end = as_date(goal.get('end_date'), None)
    if start is None or end is None or start > end:
        return None
    if (goal.get('plan') or {}).get('duration_days'):
        # The planner's target date is the day after its last budgeted day.
        if start == end:
            return None
        end -= timedelta(days=1)
    return start, end


def name_field(key, label='Name'):
    if account_name := st.session_state.get('_account_name'):
        return account_name
    st.session_state.setdefault(key, st.session_state.get('active_name', ''))
    return st.text_input(label, max_chars=100, key=key, persist_state='session').strip()


def table_and_download(rows, title, key):
    if not rows:
        st.caption(f'No {title.lower()} found.')
        return
    frame = pd.DataFrame.from_records(rows).rename(columns=LABELS)
    display = frame
    if 'Calorie source' in frame and frame['Calorie source'].eq('rest_day').any():
        kinds = frame['Calorie source'].map(dict.fromkeys(ESTIMATE_METHODS, 'Workout') | {'rest_day': 'Rest day'})
        display = frame.assign(**{'Check-in type': kinds})
    st.dataframe(display, hide_index=True)
    st.download_button('Download '+title.lower(), data=frame.to_csv(index=False).encode('utf-8'),
                       file_name=key+'.csv', mime='text/csv', key='download_'+key)


def show_goal(call):
    st.subheader('Goal')
    views = ('Weight goal', 'Body fat estimate')
    view = st.segmented_control('Goal view', views, default=views[0], required=True, key='goal_view', persist_state='session')
    if view == views[1]:
        show_body_fat(call, name_field, open_checkin_section)
        return
    name = name_field('goal_name')
    st.caption('One goal per name per day (India time). Saving again updates that day\'s goal.')
    reload_goal = st.button('Load saved goal', key='load_goal')
    if st.session_state.get('goal_owner') != name or reload_goal:
        st.session_state['goal_owner'] = name
        st.session_state['loaded_goal'] = None
        st.session_state.pop('goal_estimate_preview', None)
        set_goal_fields({})
        if name:
            try:
                profile = call('GET', '/fitness-profile', params={'user_name':name}).get('profile')
                st.session_state['loaded_goal'] = profile
                set_goal_fields(profile or {})
                if profile:
                    st.info(f"A goal is already saved under {profile['user_name']}. Its details are loaded below.")
                else:
                    st.info('No goal found for this name. Create one below.')
            except ERRORS as exc:
                st.error(str(exc))
        elif reload_goal:
            st.error('Enter a name first.')
    with st.form('goal_form'):
        goal = st.selectbox('Goal', ['lose_weight','gain_weight'],
                           format_func=lambda x: 'Lose weight' if x=='lose_weight' else 'Gain weight', key='goal_kind', persist_state='session')
        first, second = st.columns(2)
        with first:
            gender = st.selectbox('Gender', ['female','male','other','prefer_not_to_say'],
                                  format_func=lambda x:x.replace('_',' ').capitalize(), key='goal_gender', persist_state='session')
            age = st.number_input('Age (years)', min_value=13, max_value=100, step=1, key='goal_age', persist_state='session')
            height = st.number_input('Height (cm)', min_value=100., max_value=250., step=.5, key='goal_height', persist_state='session')
            start = st.date_input('Start date', key='goal_start_date', persist_state='session')
        with second:
            start_weight = st.number_input('Starting weight (kg)', min_value=20., max_value=350., step=.5, key='goal_start_weight', persist_state='session')
            target_weight = st.number_input('Target weight (kg)', min_value=20., max_value=350., step=.5, key='goal_target_weight', persist_state='session')
            end = st.date_input('End date', key='goal_end_date', persist_state='session')
        include_plan = st.checkbox('Include body-fat and duration estimates', key='goal_include_plan', persist_state='session')
        with st.expander('Measurements and activity for estimates'):
            st.caption('Use a tape around the body. Leave all measurements blank for the BMI-based estimate.')
            measure_columns = st.columns(3)
            measurement_labels = {'neck_cm': 'Neck circumference (cm)', 'waist_cm': 'Waist circumference (cm)',
                                  'hip_cm': 'Hip circumference (cm, female equation)'}
            measurement_help = {'neck_cm': 'Measure just below the larynx.',
                                'waist_cm': 'Male equation: measure at the navel. Female equation: measure at the narrowest waist.',
                                'hip_cm': 'Measure at the widest point around the hips.'}
            measurements = {}
            for column, (field, (low, high)) in zip(measure_columns, MEASUREMENTS.items()):
                measurements[field] = column.number_input(measurement_labels[field], min_value=float(low),
                    max_value=float(high), value=None, step=0.5, key='goal_' + field,
                    help=measurement_help[field], persist_state='session')
            activity = st.selectbox('Usual activity', options=list(ACTIVITY_LEVELS),
                format_func=lambda item: ACTIVITY_LEVELS[item][0], key='goal_activity', persist_state='session')
            st.caption('For adults aged 18–78. Skip automatic targets during pregnancy or breastfeeding, or when you have a prescribed diet.')
        buttons = st.columns(2)
        save = buttons[0].form_submit_button('Save goal', type='primary')
        preview = buttons[1].form_submit_button('Preview estimates')
    if save or preview:
        payload = {'user_name':name or 'Preview', 'goal':goal, 'gender':gender,
                   'age':int(age), 'height_cm':float(height), 'starting_weight_kg':float(start_weight),
                   'target_weight_kg':float(target_weight), 'start_date':start.isoformat(), 'end_date':end.isoformat()}
        if include_plan or preview:
            inputs = {'activity_level': activity, **{key: value for key, value in measurements.items() if value is not None}}
            existing = st.session_state.get('loaded_goal') or {}
            old_plan = existing.get('plan') or {}
            if old_plan.get('duration_days') and old_plan['inputs'] == inputs and all(existing.get(key) == payload[key] for key in GOAL_FIELDS):
                inputs['duration_days'] = old_plan['duration_days']
            payload['planning'] = inputs
        try:
            if preview:
                st.session_state.pop('goal_estimate_preview', None)
                st.session_state['goal_estimate_preview'] = call('POST', '/goal-plan', json=payload)['plan']
            elif not name:
                st.error('Enter your name before saving.')
            else:
                result = call('PUT', '/fitness-profile', json=payload)
                st.session_state.pop('goal_estimate_preview', None)
                st.session_state['loaded_goal'] = result['profile']
                st.session_state['active_name'] = name
                for key in ('duration_name','daily_name','food_name','analytics_name','history_name'):
                    st.session_state[key] = name
                for key in ('analytics_data', 'weekly_summary', 'tracker_history', 'duration_owner', 'daily_context'):
                    st.session_state.pop(key, None)
                profile = result['profile']
                saved_name = profile['user_name']
                saved_date = profile.get('goal_date', '')
                action = profile.get('save_action', 'created')
                if action == 'unchanged':
                    st.info(f"This goal is already saved for {saved_name} on {saved_date}.")
                elif action == 'updated':
                    st.success(f"Goal updated for {saved_name} on {saved_date}.")
                else:
                    st.success(f"Goal saved for {saved_name} on {saved_date}. Continue to Daily check-in.")
        except ERRORS as exc:
            st.error(str(exc))
    profile = st.session_state.get('loaded_goal')
    if profile:
        saved_date = profile.get('goal_date') or str(profile.get('updated_at') or '')[:10]
        st.text(f"Name: {profile['user_name']} | Saved date: {saved_date or 'Not recorded'}")
        a,b = st.columns(2)
        a.metric('Starting weight',f"{profile['starting_weight_kg']:.1f} kg")
        b.metric('Target weight',f"{profile['target_weight_kg']:.1f} kg")
        if profile.get('start_date') and profile.get('end_date'):
            st.caption(f"Planned dates: {profile['start_date']} to {profile['end_date']}.")
        else:
            st.caption('This earlier goal has no dates yet. Add dates and save to update it.')
    estimate = st.session_state.get('goal_estimate_preview') or (profile or {}).get('plan')
    if estimate:
        a, b = st.columns(2)
        a.metric('Estimated body fat', f"{estimate['body_fat_percent']:.1f}%")
        b.metric('Minimum planning duration', f"{estimate['minimum_days']} days")
        st.caption(f"{estimate['body_fat_method']}. This is a planning scenario and actual progress varies.")
        if (profile or {}).get('plan'):
            st.caption('Open Goal duration to choose a timeframe and review intake and energy targets.')
        elif not include_plan:
            st.caption('Select Include body-fat and duration estimates before saving to keep these estimates.')


def set_goal_fields(profile):
    plan = profile.get('plan') or {}
    inputs = plan.get('inputs', {})
    st.session_state.update({
        'goal_kind':profile.get('goal','lose_weight'), 'goal_gender':profile.get('gender','prefer_not_to_say'),
        'goal_age':int(profile.get('age',25)), 'goal_height':float(profile.get('height_cm',170)),
        'goal_start_weight':float(profile.get('starting_weight_kg',70)),
        'goal_target_weight':float(profile.get('target_weight_kg',65)),
        'goal_start_date':as_date(profile.get('start_date'),date.today()),
        'goal_end_date':as_date(profile.get('end_date'),date.today()+timedelta(days=30)),
        'goal_include_plan':bool(plan), 'goal_activity':inputs.get('activity_level', 'mostly_sitting'),
        **{'goal_' + key: inputs.get(key) for key in MEASUREMENTS},
    })


def show_plan_totals(plan):
    table = [
        {'Period': label, **{column: plan['totals'][period][key] for key, column in PLAN_METRICS.items()}}
        for period, label in PLAN_PERIODS.items()
    ]
    st.dataframe(table, hide_index=True, alt='Estimated energy use, calories to eat and protein by period')
    st.caption('Total energy used includes rest and usual activity. A negative balance is a deficit. A positive balance is a surplus.')


def show_goal_duration(call):
    st.subheader('Goal duration')
    name = name_field('duration_name')
    reload = st.button('Load goal estimates', key='load_goal_duration')
    if st.session_state.get('duration_owner') != name or reload:
        st.session_state['duration_owner'] = name
        st.session_state['duration_profile'] = None
        st.session_state.pop('duration_preview', None)
        if name:
            try:
                profile = call('GET', '/fitness-profile', params={'user_name': name})['profile']
                st.session_state['duration_profile'] = profile
                plan = (profile or {}).get('plan')
                if plan:
                    st.session_state['goal_duration_days'] = plan.get('duration_days', plan['minimum_days'])
            except ERRORS as exc:
                st.error(str(exc))
    profile = st.session_state.get('duration_profile')
    plan = (profile or {}).get('plan')
    if not plan:
        st.info('Save a profile with body-fat and duration estimates in Goal, then load it here.')
        return
    minimum, maximum = plan['minimum_days'], plan['maximum_days']
    st.write(f"Choose {minimum}–{maximum} days to plan for {profile['target_weight_kg']:g} kg from {profile['starting_weight_kg']:g} kg.")
    duration = st.number_input('Goal duration (days)', min_value=minimum, max_value=maximum, step=1,
                               key='goal_duration_days', persist_state='session')
    payload = {'user_name': name, **{field: profile[field] for field in GOAL_FIELDS},
               'planning': {**plan['inputs'], 'duration_days': duration}}
    a, b = st.columns(2)
    preview = a.button('Calculate targets', key='calculate_goal_targets')
    save = b.button('Save duration and targets', type='primary', key='save_goal_targets')
    if preview or save:
        try:
            if preview:
                st.session_state['duration_preview'] = call('POST', '/goal-plan', json=payload)['plan']
            else:
                profile = call('PUT', '/fitness-profile', json=payload)['profile']
                st.session_state['duration_profile'] = profile
                st.session_state.pop('duration_preview', None)
                for key in ('goal_owner', 'analytics_data', 'weekly_summary', 'tracker_history', 'daily_context'):
                    st.session_state.pop(key, None)
                plan = profile['plan']
                st.success('Duration and targets saved to goal history.')
        except ERRORS as exc:
            st.error(str(exc))
    result = st.session_state.get('duration_preview') or plan
    if result.get('duration_days') == duration:
        st.metric('Target date', result['end_date'])
        show_plan_totals(result)
        st.caption(f"{result['energy_method']}. Reassess the estimates as your weight or activity changes.")


def set_daily_fields(profile, entry):
    gender = entry.get('gender')
    if gender is None and entry.get('calorie_source') not in {ACTIVITY_CALORIE_SOURCE, WEEE_SOURCE}:
        gender = profile.get('gender')
    st.session_state.update({
        'daily_rest_day':entry.get('calorie_source') == 'rest_day',
        'daily_age':int(entry.get('age') or profile.get('age',25)),
        'daily_gender':gender if gender in {'male','female'} else None,
        'daily_weight':float(entry.get('weight_kg') or profile.get('starting_weight_kg',70)),
        'daily_duration':min(300.,max(1.,float(entry.get('workout_duration_minutes') or 45))),
        'daily_heart_rate':float(entry.get('heart_rate_bpm') or 130),
        'daily_workout_type':entry.get('workout_type'),
    })
    for field in ('calories_consumed','protein_grams','pushups','situps'):
        value = entry.get(field)
        st.session_state['daily_'+field] = (int(value) if field in {'pushups','situps'} else float(value)) if value is not None else None


def open_checkin_section(section, name, day, entry=None):
    fields = {'Goal': 'goal_name', 'Goal duration': 'duration_name', 'Food log': 'food_name',
              'Analytics': 'analytics_name', 'Workout history': 'history_name'}
    st.session_state['tracker_section'] = section
    if section in fields:
        st.session_state[fields[section]] = name
    if section == 'Food log':
        st.session_state['food_date'] = day
        st.session_state['food_view'] = FOOD_VIEWS[0]
    elif section == 'Analytics':
        st.session_state['analytics_dates'] = (day - timedelta(days=30), day)
        st.session_state['analytics_refresh_requested'] = True
    elif section == 'Workout history':
        st.session_state['history_refresh_requested'] = True
    elif section == 'Fitness chat' and entry:
        minutes, weight = entry.get('workout_duration_minutes'), entry.get('weight_kg')
        if minutes is not None and weight is not None:
            workout = entry.get('workout_type') or '[workout type]'
            draft = f'I did {workout} for {minutes:g} minutes at {weight:g} kg.'
            if (heart := entry.get('heart_rate_bpm')) is not None:
                draft += f' Average heart rate {heart:g} bpm.'
            if (age := entry.get('age')) is not None:
                draft += f' Age {age}.'
                if age < MIN_ADULT_REFERENCE_AGE and entry.get('gender') in {'male', 'female'}:
                    draft += f" Gender {entry['gender']}."
            st.session_state['checkin_chat_draft'] = draft + ' What is my Daily check-in calorie estimate?'


def show_checkin_targets(name, day, profile, entry, food_log):
    if not name:
        return
    plan = profile.get('plan') or {}
    daily = (plan.get('totals') or {}).get('day')
    coverage = goal_coverage(profile)
    covered = coverage is not None and coverage[0] <= day <= coverage[1]
    st.subheader('Goal and nutrition for this day')
    if profile:
        goal_text = f"Target weight {profile['target_weight_kg']:g} kg"
        if profile.get('end_date'):
            goal_text += f" · {profile['end_date']}"
        if plan.get('body_fat_percent') is not None:
            goal_text += f" · {plan['body_fat_percent']:.1f}% estimated body fat at goal setup"
        st.caption(goal_text)
        if covered and entry.get('weight_kg') is not None:
            weight = entry['weight_kg']
            difference = round(weight - profile['target_weight_kg'], 1)
            if difference:
                direction = 'above' if difference > 0 else 'below'
                st.caption(f'Checked in at {weight:.1f} kg · {abs(difference):.1f} kg {direction} target')
            else:
                st.caption(f'Checked in at the target weight of {weight:.1f} kg')
    if daily and not covered:
        daily = None
        st.info('This day falls outside your current plan dates.')
    elif not daily:
        section = 'Goal duration' if plan else 'Goal'
        st.caption('Save a goal with estimates and a duration to see your daily targets here.')
        st.button(f'Open {section}', key='daily_open_goal', on_click=open_checkin_section, args=(section, name, day))

    if food_log and food_log['entries']:
        nutrition = food_log['daily_totals']
        logged, protein = nutrition['calories_kcal'], nutrition['protein_g']
        source = 'Food log'
    elif food_log:
        logged, protein = entry.get('calories_consumed'), entry.get('protein_grams')
        source = 'Manual check-in' if logged is not None or protein is not None else 'No food logged'
    else:
        logged, protein, source = None, None, 'Food totals unavailable'

    a, b, c = st.columns(3)
    for column, label, value, target, unit in (
        (a, 'Calories logged', logged, daily['intake_kcal'] if daily else None, 'kcal'),
        (b, 'Protein logged', protein, daily['protein_g'] if daily else None, 'g'),
    ):
        amount = f'{value:,.1f} {unit}' if value is not None else '—'
        column.metric(label, amount)
        if target is not None:
            column.caption(f'Daily target {target:,} {unit}')
    if daily:
        c.metric('Planned total daily burn', f"{daily['burn_kcal']:,} kcal")
        c.caption('Includes rest and usual activity.')
    st.caption(source)
    st.button('Open food log for this day', key='daily_open_food', on_click=open_checkin_section,
              args=('Food log', name, day))


def show_daily(call, base, headers):
    st.subheader('Daily check-in')
    name = name_field('daily_name')
    entry_date = st.date_input('Date', key='daily_date', persist_state='session')
    day_str = entry_date.isoformat()
    owner = (name, day_str)
    refresh = st.button('Refresh day', key='load_checkin', disabled=not name)
    context = st.session_state.get('daily_context') or {}
    context_owner = (base, tuple(headers.items()), name, day_str)
    load_day = refresh or context.get('owner') != context_owner
    if load_day:
        profile = {}
        entry = {}
        if name:
            try:
                profile = call('GET', '/fitness-profile', params={'user_name': name}).get('profile') or {}
                rows = call('GET', '/progress', params={'user_name': name, 'entry_date': day_str})['entries']
                entry = next((row for row in rows if row['entry_date'] == day_str), {})
            except ERRORS as exc:
                st.error(str(exc))
                return
        set_daily_fields(profile, entry)
        context = {'owner': context_owner, 'profile': profile, 'entry': entry}
        st.session_state['daily_context'] = context
    food_log = st.session_state.get('food_log') or {}
    if name and (load_day or food_log.get('owner') != owner):
        try:
            load_food_log(call, name, entry_date)
            food_log = st.session_state['food_log']
        except ERRORS as exc:
            food_log = {}
            st.warning(f'Food totals are temporarily unavailable. {exc}')
    profile, entry = context['profile'], context['entry']
    summary = st.container()
    st.subheader('Weight and activity')
    st.caption('Saving again for the same name and date updates that check-in.')
    rest_day = st.toggle('Rest day', key='daily_rest_day', persist_state='session')
    if rest_day and entry.get('workout_duration_minutes') is not None:
        st.info('Saving this rest day will replace the workout check-in for this date.')
    workout_types = []
    if not rest_day:
        try:
            choices = catalog(base, tuple(headers.items()), '/workout-types')
            workout_types = [item['value'] for item in choices['types']]
        except ERRORS as exc:
            st.warning(f'Workout types are unavailable. You can still save a rest day. {exc}')
        if workout_types and st.session_state.get('daily_workout_type') not in workout_types:
            st.session_state['daily_workout_type'] = None
    previous_duration = entry.get('workout_duration_minutes')
    if not rest_day and previous_duration is not None and not 1 <= previous_duration <= 300:
        st.info('Review the duration before saving this older check-in. The prediction supports 1–300 minutes.')
    with st.form('daily_form'):
        weight = st.number_input('Weight (kg)',min_value=20.,max_value=350.,step=.1,key='daily_weight', persist_state='session')
        if not rest_day:
            first, second = st.columns(2)
            with first:
                age = st.number_input('Age (years)',min_value=10,max_value=100,step=1,key='daily_age', persist_state='session')
                duration = st.number_input('Workout duration (minutes)',min_value=1.,max_value=300.,step=1.,key='daily_duration', persist_state='session')
                workout = st.selectbox('Workout type', options=workout_types, index=None, key='daily_workout_type',
                                       help='Exercise 1–10 use the general conditioning range because their source names are unknown.',
                                       persist_state='session')
            with second:
                gender = st.selectbox(
                    f'Gender (optional from age {MIN_ADULT_REFERENCE_AGE})', ['female', 'male'],
                    index=None, format_func=str.capitalize, key='daily_gender',
                    placeholder='Select or leave blank', persist_state='session',
                )
                heart = st.number_input('Average workout heart rate (bpm)',min_value=30.,max_value=240.,step=1.,
                                        key='daily_heart_rate', persist_state='session')
        details = st.container() if rest_day else st.expander('Optional nutrition and strength details')
        with details:
            left, right = st.columns(2)
            consumed = left.number_input('Calories consumed (optional)',min_value=0.,max_value=15000.,value=None,key='daily_calories_consumed', persist_state='session')
            protein = right.number_input('Protein (g, optional)',min_value=0.,max_value=500.,value=None,key='daily_protein_grams', persist_state='session')
            if not rest_day:
                pushups = left.number_input('Push-ups',min_value=0,max_value=5000,value=None,key='daily_pushups', persist_state='session')
                situps = right.number_input('Sit-ups',min_value=0,max_value=5000,value=None,key='daily_situps', persist_state='session')
            st.caption('These optional nutrition totals stay separate from the itemized food log.')
        save = st.form_submit_button('Save rest day' if rest_day else 'Save and estimate calories',
                                     type='primary', disabled=not rest_day and not workout_types)
    if save:
        payload = {'user_name': name, 'entry_date': day_str, 'weight_kg': float(weight),
                   'rest_day': rest_day, 'calories_consumed': consumed, 'protein_grams': protein}
        if not rest_day:
            payload.update(age=age, gender=gender, workout_type=workout, workout_duration_minutes=duration,
                           heart_rate_bpm=heart, pushups=pushups, situps=situps)
        try:
            result = call('POST', '/progress', json=payload)
            entry = result['entry']
            st.session_state['daily_context'] = {**context, 'entry': entry}
            st.session_state['active_name'] = name
            for key in ('analytics_data', 'weekly_summary', 'tracker_history'):
                st.session_state.pop(key, None)
            st.success('Rest day saved.' if rest_day else 'Daily check-in and calorie estimate saved.')
        except ERRORS as exc:
            st.error(str(exc))
    with summary:
        show_checkin_targets(name, entry_date, profile, entry, food_log)
    saved_rest_day = entry.get('calorie_source') == 'rest_day'
    if saved_rest_day:
        st.caption('Saved check-in: Rest day')
    elif entry.get('calories_burned') is not None:
        source = entry.get('calorie_source')
        label = 'Estimated workout calories' if source in ESTIMATE_METHODS else 'Recorded workout calories'
        st.metric(label, f"{entry['calories_burned']:.2f} kcal")
        if source == WEEE_SOURCE:
            st.caption('WEEE-calibrated session energy including rest.')
        elif source == ACTIVITY_CALORIE_SOURCE:
            st.caption('Estimated session energy including rest. Uses workout type, weight, average heart rate, duration, and age.')
            if entry['workout_type'] not in ACTIVITY_MET_RANGES:
                st.caption('This unnamed exercise code uses a general conditioning range.')
        elif source == 'model':
            st.caption('Saved using the earlier calorie model. The activity-based method is available from age 19.')
        show_calorie_details(entry, key='daily_calorie_details')
    if name and entry:
        links = [('View analytics', 'Analytics'), ('View workout history', 'Workout history')]
        if not saved_rest_day:
            links.append(('Draft a chat question', 'Fitness chat'))
        for column, (label, section) in zip(st.columns(len(links)), links):
            column.button(label, key=f'daily_open_{section.lower().replace(" ", "_")}',
                          on_click=open_checkin_section, args=(section, name, entry_date, entry))


def load_food_log(call,name,day):
    result = call('GET','/food-entries',params={'user_name':name,'entry_date':day.isoformat()})
    st.session_state['food_log'] = {'owner':(name,day.isoformat()),**result}


def show_food(call,base,headers):
    with st.container(border=True):
        intro, photo = st.columns([7, 4], vertical_alignment='center')
        with intro:
            st.subheader('Food log')
            st.caption('Search for foods or use a saved meal to log calories and protein.')
        photo.image(
            PROJECT_ROOT / 'frontend' / 'assets' / 'food-log.jpg',
            width='stretch',
            alt='A bowl of yogurt with oats and fresh berries',
        )
    day = st.date_input('Date', key='food_date', persist_state='session')
    name = name_field('food_name')
    st.session_state.setdefault('food_view', FOOD_VIEWS[0])
    section = st.segmented_control('Food log view', FOOD_VIEWS, required=True, key='food_view', persist_state='session')
    if section == FOOD_VIEWS[1]:
        show_saved_meals(call, name, day)
        return
    if day is None:
        return
    diet = st.selectbox('Food type',['veg','non_veg'],format_func=lambda x:'Veg' if x=='veg' else 'Non-veg',
                        key='food_diet',persist_state='session')
    st.caption('Eggs are non-veg. Milk and dairy are veg. Categories use dataset ingredient descriptions; foods with unclear ingredients are excluded from these filters.')
    query = st.text_input('Search food items (optional)',key='food_query',persist_state='session').strip().casefold()
    try:
        result = catalog(base,tuple(headers.items()),'/foods',(('diet_type',diet),))
    except ERRORS as exc:
        st.error(str(exc)); return
    foods = [food for food in result['foods'] if query in food['description'].casefold()]
    st.caption(f"{len(foods)} matching items from {result['count']} categorized items. {result['counts']['unclassified']} catalog items have an unclear category.")
    if foods:
        by_id = {food['fdc_id']:food for food in foods}
        selected = st.selectbox('Food item',list(by_id),format_func=lambda x:by_id[x]['description'],
                                index=None,placeholder='Select a food from the dataset',key='food_item_'+diet, persist_state='session')
        if selected is not None:
            food = by_id[selected]
            portions = [part for part in food.get('portions',[]) if .1 <= part['grams'] <= 5000]
            index = st.selectbox('Serving size',range(len(portions)+1),
                format_func=lambda x:'Enter grams' if x==0 else f"{portions[x-1]['description']} ({portions[x-1]['grams']:g} g)",
                key=f'food_portion_{selected}', persist_state='session')
            grams = st.number_input('Amount eaten (grams)',min_value=.1,max_value=5000.,
                value=100. if index==0 else float(portions[index-1]['grams']),step=10.,key=f'food_amount_{selected}_{index}', persist_state='session')
            a,b = st.columns(2)
            a.metric('Estimated calories',f"{food['calories_kcal_per_100g']*grams/100:.1f} kcal")
            b.metric('Estimated protein',f"{food['protein_g_per_100g']*grams/100:.1f} g")
            if st.button('Add food to this day',key='add_food'):
                try:
                    call('POST','/food-entries',json={'user_name':name,'entry_date':day.isoformat(),
                         'fdc_id':selected,'amount_g':float(grams),'diet_type':diet})
                    load_food_log(call,name,day)
                    st.success('Food and nutrition amounts saved.')
                except ERRORS as exc:
                    st.error(str(exc))
    else:
        st.info('No foods match this search and food type.')
    if st.button('Load food log for this day',key='load_food_log'):
        try:
            load_food_log(call,name,day)
        except ERRORS as exc:
            st.error(str(exc))
    log = st.session_state.get('food_log')
    if log and log['owner']==(name,day.isoformat()):
        a,b = st.columns(2)
        a.metric('Food log calories',f"{log['daily_totals']['calories_kcal']:.1f} kcal")
        b.metric('Food log protein',f"{log['daily_totals']['protein_g']:.1f} g")
        table_and_download(log['entries'],'Food entries','food_entries')
        if log['entries']:
            entries = {row['entry_id']:row for row in log['entries']}
            remove = st.selectbox('Remove an item if needed',list(entries),
                format_func=lambda x:f"{entries[x]['food_description']} · {entries[x]['amount_g']:g} g",key='remove_food_id', persist_state='session')
            if st.button('Remove selected food',key='delete_food'):
                try:
                    call('DELETE',f'/food-entries/{remove}',params={'user_name':name})
                    load_food_log(call,name,day)
                    st.rerun()
                except ERRORS as exc:
                    st.error(str(exc))


def show_analytics_goal(goals, dates, checkins, foods):
    selected_start, selected_end = dates
    comparisons = {}
    for goal in goals:
        coverage = goal_coverage(goal)
        if coverage is None:
            continue
        start, end = max(coverage[0], selected_start), min(coverage[1], selected_end)
        if start <= end:
            comparisons[goal['goal_log_id']] = (goal, start.isoformat(), end.isoformat())
    if not comparisons:
        st.caption('No saved goal covers any days in this date range.')
        return

    st.subheader('Saved goal targets')
    goal_id = next(iter(comparisons))
    if len(comparisons) > 1:
        selection_key = 'analytics_goal_version'
        if st.session_state.get(selection_key) not in comparisons:
            st.session_state.pop(selection_key, None)
        goal_id = st.selectbox('Goal to compare', list(comparisons), key=selection_key,
                               format_func=lambda item: format_analytics_goal(comparisons[item][0]))
    goal, start, end = comparisons[goal_id]
    st.caption(f'Comparison dates: {start} to {end}.')
    daily = ((goal.get('plan') or {}).get('totals') or {}).get('day')
    if daily:
        a, b = st.columns(2)
        a.metric('Daily calorie target', f"{daily['intake_kcal']:,} kcal")
        b.metric('Daily protein target', f"{daily['protein_g']:,} g")
        covered_foods = [row for row in foods if start <= row['entry_date'] <= end]
        food_days = len({row['entry_date'] for row in covered_foods})
        if food_days:
            calories = sum(float(row['calories_kcal']) for row in covered_foods) / food_days
            protein = sum(float(row['protein_g']) for row in covered_foods) / food_days
            a, b = st.columns(2)
            a.metric('Average logged calories', f'{calories:,.1f} kcal')
            b.metric('Average logged protein', f'{protein:,.1f} g')
            noun = 'day' if food_days == 1 else 'days'
            st.caption(f'Food averages use the {food_days} {noun} with entries in the comparison window.')
        else:
            st.caption('No food entries fall within the comparison dates.')
    else:
        st.caption('This goal has no saved daily calorie or protein targets.')

    latest = max((row for row in checkins if start <= row['entry_date'] <= end),
                 key=lambda row: row['entry_date'], default=None)
    a, b = st.columns(2)
    a.metric('Goal weight', f"{goal['target_weight_kg']:g} kg")
    if latest is not None:
        weight = float(latest['weight_kg'])
        difference = round(weight - float(goal['target_weight_kg']), 1)
        if difference:
            direction = 'above' if difference > 0 else 'below'
            a.caption(f'{abs(difference):.1f} kg {direction} target')
        b.metric('Latest check-in during goal', f'{weight:.1f} kg')
        b.caption(latest['entry_date'])
    else:
        b.caption('No check-ins fall within the comparison dates.')


def format_analytics_goal(goal):
    return (f"{goal['target_weight_kg']:g} kg · starts {goal['start_date']} · target date {goal['end_date']}"
            f" · saved {goal['goal_date']}")


def show_weekly_summary(call, name, end, refresh):
    st.subheader('Weekly progress')
    owner = (name, end.isoformat())
    cached = st.session_state.get('weekly_summary')
    if refresh or not cached or cached[0] != owner:
        try:
            result = call('GET', '/weekly-progress', params={'user_name': name, 'end_date': owner[1]})
            cached = (owner, result['summary'])
            st.session_state['weekly_summary'] = cached
        except ERRORS as exc:
            st.warning(str(exc))
            return
    summary = cached[1]
    st.caption(f"{summary['start_date']} to {summary['end_date']}")
    left, middle, right = st.columns(3, vertical_alignment='bottom')
    left.metric('Check-in days', f"{summary['checkin_days']} / 7")
    middle.metric('Workout minutes', f"{summary['workout_minutes']:g}")
    change = summary['weight_change_kg']
    right.metric('Weight change', f'{change:+g} kg' if change is not None else '—')
    weights = pd.DataFrame(summary['weights']).dropna(subset=['weight_kg'])
    if len(weights) > 1:
        weights['date'] = pd.to_datetime(weights['date'])
        st.line_chart(weights, x='date', y='weight_kg', x_label='Check-in date', y_label='Weight (kg)',
                      alt='Body weight at check-ins during the selected seven days')
    elif len(weights) == 1:
        weight = weights.iloc[0]
        st.caption(f"One weight logged · {weight['weight_kg']:g} kg on {weight['date']}")
    else:
        st.caption('Log a check-in to start your weight trend.')
    if progress := summary['goal_progress']:
        percent = 100 if progress['fraction'] == 1 else min(99, round(progress['fraction'] * 100))
        st.progress(percent, text=f"{percent}% of weight goal · {progress['target_weight_kg']:g} kg target")
        if progress['fraction'] == 1:
            st.caption(f"Target reached on the {progress['measured_on']} check-in.")
        else:
            st.caption(f"{progress['remaining_kg']:g} kg to target as of {progress['measured_on']}.")


def show_model_benchmark(call):
    with st.expander('Independent calorie benchmark', key='model_benchmark', on_change='rerun') as panel:
        if not panel.open:
            return
        try:
            report = call('GET', '/model-benchmark')['report']
        except ERRORS as exc:
            st.warning(str(exc))
            return
        overall = report['overall']
        st.metric('Mean absolute error', f"{overall['mae_kcal']:.1f} kcal")
        st.caption(f"{overall['bouts']} laboratory bouts across {overall['participants']} participants. "
                   f"Reference measurements from {report['study']}. This benchmark covers the bundled duration-only model.")
        labels = {'activity': 'Activity', 'duration_minutes': 'Minutes', 'bouts': 'Bouts',
                  'mae_kcal': 'Mean absolute error (kcal)', 'bias_kcal': 'Mean signed error (kcal)'}
        for key, title in (('by_activity', 'Error by activity'), ('by_duration', 'Error by duration')):
            rows = pd.DataFrame(report[key])
            columns = [column for column in labels if column in rows]
            st.caption(title)
            st.dataframe(rows[columns].rename(columns=labels), hide_index=True, alt=title)


def show_running_cycling_benchmark(call):
    with st.expander('Running and cycling benchmark', key='weee_benchmark', on_change='rerun') as panel:
        if not panel.open:
            return
        try:
            report = call('GET', '/running-cycling-benchmark')['report']
        except ERRORS as exc:
            st.warning(str(exc))
            return
        overall = report['overall']
        st.caption(f"Mean absolute error in kcal per segment. Lower values indicate closer estimates. "
                   f"{overall['bouts']} segments from {overall['participants']} held-out participants, "
                   "with reference energy derived from measured oxygen uptake.")
        st.dataframe([
            {'Activity': row['activity'], 'Segments': row['bouts'],
             'Duration-only model': row['models']['bundled_duration_only']['mae_kcal'],
             'Generic Cardio': row['models']['generic_cardio']['mae_kcal'],
             'WEEE calibration': row['models'][WEEE_SOURCE]['mae_kcal']}
            for row in [{'activity': 'Overall', **overall}, *report['by_activity']]
        ], hide_index=True, alt='Mean absolute calorie error by activity and estimator')
        st.caption(f"The comparison covers 3–5 minute segments. [View the WEEE dataset]({WEEE_DATASET_URL}).")


def show_analytics(call):
    st.subheader('Analytics')
    name = name_field('analytics_name','Name (leave blank for all profiles)')
    st.session_state.setdefault('analytics_dates', (date.today() - timedelta(days=30), date.today()))
    dates = st.date_input('Date range', key='analytics_dates', persist_state='session')
    requested = st.session_state.pop('analytics_refresh_requested', False)
    refresh = st.button('Refresh analytics',key='refresh_analytics') or requested
    if name and len(dates) == 2:
        show_weekly_summary(call, name, dates[-1], refresh)
    if len(dates) == 2:
        show_body_fat_progress(call, name, dates)
    show_model_benchmark(call)
    show_running_cycling_benchmark(call)
    show_monthly_report(call, name)
    if refresh:
        try:
            data = call('GET','/history',params={'user_name':name} if name else {})
            st.session_state['analytics_data'] = {'owner':name,**data}
        except ERRORS as exc:
            st.error(str(exc))
    data = st.session_state.get('analytics_data')
    if not data or data['owner']!=name:
        st.caption('Refresh analytics to view your saved check-ins and food log.'); return
    if len(dates)!=2:
        st.info('Select both a start and end date.'); return
    begin,end = [value.isoformat() for value in dates]
    rows = [row for row in data['checkins'] if begin<=row['entry_date']<=end]
    foods = [row for row in data['foods'] if begin<=row['entry_date']<=end]
    estimated = [row for row in rows if row.get('calorie_source') in ESTIMATE_METHODS]
    a,b,c = st.columns(3)
    a.metric('Daily check-ins',len(rows))
    b.metric('Estimated workout calories',f"{sum(float(row['calories_burned'] or 0) for row in estimated):.1f} kcal")
    c.metric('Logged food calories',f"{sum(float(row['calories_kcal']) for row in foods):.1f} kcal")
    st.caption('Workout estimates and food intake are separate totals. Older manually entered calorie values are retained in history.')
    if name:
        show_analytics_goal(data.get('goals', []), dates, rows, foods)
    if estimated:
        frame = pd.DataFrame(estimated)
        daily = frame.pivot_table(index='entry_date', columns='calorie_source', values='calories_burned', aggfunc='sum')
        daily = daily.rename(columns=ESTIMATE_METHODS)
        st.line_chart(daily)
        by_type = frame.groupby('workout_type')['workout_duration_minutes'].sum().rename('Minutes')
        st.bar_chart(by_type)
    if foods:
        frame = pd.DataFrame(foods)
        frame['diet_type'] = frame['diet_type'].fillna('unclassified').replace({'veg':'Veg','non_veg':'Non-veg','unclassified':'Unclassified'})
        st.bar_chart(frame.groupby('diet_type',dropna=False)['calories_kcal'].sum().rename('Food calories'))
        st.line_chart(frame.groupby('entry_date')['calories_kcal'].sum().rename('Food calories (kcal)'))
        st.line_chart(frame.groupby('entry_date')['protein_g'].sum().rename('Protein (g)'))
    if name and rows:
        frame = pd.DataFrame(rows).sort_values('entry_date')
        st.line_chart(frame.set_index('entry_date')[['weight_kg']].rename(columns={'weight_kg':'Weight (kg)'}))
        strength = frame.set_index('entry_date')[['pushups','situps']]
        if strength.notna().any().any():
            st.line_chart(strength)
    table_and_download(rows,'Daily check-ins','analytics_checkins')


def format_goal_history(goals):
    rows = []
    for goal in goals:
        row = dict(goal)
        plan = row.pop('plan', None)
        if plan:
            row.update({'Body fat estimate (%)': plan['body_fat_percent'], 'Body fat equation': plan['body_fat_method'],
                        'Minimum planning days': plan['minimum_days'], 'Selected days': plan.get('duration_days')})
            row.update({f"{PLAN_PERIODS[period]} · {PLAN_METRICS[key]}": value
                        for period, totals in plan.get('totals', {}).items() for key, value in totals.items()})
        rows.append(row)
    return rows


def show_history(call):
    st.subheader('Workout history')
    name = name_field('history_name','Name (leave blank for all profiles)')
    requested = st.session_state.pop('history_refresh_requested', False)
    if st.button('Load workout history',key='load_history') or requested:
        try:
            result = call('GET','/history',params={'user_name':name} if name else {})
            st.session_state['tracker_history'] = {'owner':name,**result}
        except ERRORS as exc:
            st.error(str(exc))
    history = st.session_state.get('tracker_history')
    if history and history['owner']==name:
        for key,title in [('goals','Goal history'),('checkins','Daily check-ins'),('foods','Food entries'),('workouts','Earlier calorie predictions')]:
            st.subheader(title)
            rows = format_goal_history(history[key]) if key == 'goals' else history[key]
            table_and_download(rows,title,'history_'+key)
    else:
        st.caption('Load history to view goals, check-ins, food entries, and earlier predictions.')


def chat_profile_inputs():
    """Use saved age and gender only when the current profile is known in this session."""
    active_name = st.session_state.get('active_name', '')
    context = st.session_state.get('daily_context') or {}
    for profile in (context.get('profile'), st.session_state.get('loaded_goal')):
        if profile and (not active_name or profile.get('user_name', '').casefold() == active_name.casefold()):
            entry = context.get('entry', {}) if profile is context.get('profile') else {}
            gender = entry.get('gender') or profile.get('gender')
            return entry.get('age') or profile.get('age'), gender if gender in {'male', 'female'} else None
    return None, None


def show_chat(call):
    st.subheader('Fitness chat')
    st.caption('Use the workout type, weight, average heart rate, duration, and age from your Daily check-in for a matching estimate.')
    profile_age, gender = chat_profile_inputs()
    first, second = st.columns(2)
    weight = first.number_input('Body weight for estimates (kg)', min_value=20., max_value=350.,
                                value=None, step=0.5, key='chat_weight', persist_state='session')
    age = second.number_input('Age for estimates (optional)', min_value=10, max_value=100, value=None,
                              step=1, key='chat_age', persist_state='session',
                              help='If blank, the chat uses your active profile’s age when available. An age in your message takes priority.')
    use_gemini = st.checkbox('Allow Gemini for questions the local calculator cannot answer', key='chat_use_gemini',
                             help='Recent chat messages go to Google when Gemini is needed.', persist_state='session')
    if use_gemini:
        st.caption('Gemini requires a key on the API server. For workout questions, include your weight in the message if you want Gemini to use it.')
    if st.button('Clear chat', key='clear_fitness_chat'):
        st.session_state.pop('fitness_chat_messages', None)
        st.session_state.pop('checkin_chat_draft', None)
    examples = {
        'Check-in example': 'Cardio, weight 70 kg, average heart rate 130 bpm, duration 45 minutes, age 25. Calories?',
        'Run example': 'I weigh 70 kg and ran 5 km in 30 minutes. How many calories did I burn?',
        'Meal example': 'How much protein and how many calories are in 100 g of cooked rice and 50 g of cooked chicken?',
        'Oil example': 'How many calories and how much protein are in 10 mL of Freedom sunflower oil?',
    }
    for column, (label, prompt) in zip(st.columns(len(examples)), examples.items()):
        if column.button(label, key='chat_example_' + label.split()[0].lower()):
            st.session_state['checkin_chat_draft'] = prompt
    messages = st.session_state.setdefault('fitness_chat_messages', [])
    for item in messages:
        with st.chat_message('user' if item['role'] == 'user' else 'assistant'):
            if item['role'] == 'user':
                st.text(item['text'])
            else:
                st.markdown(item['text'])
                if item.get('source') == 'gemini':
                    st.caption('Gemini')
    draft_question = None
    if 'checkin_chat_draft' in st.session_state:
        with st.form('checkin_chat_form'):
            draft_text = st.text_area('Question draft', max_chars=600, key='checkin_chat_draft')
            if st.form_submit_button('Send question'):
                draft_question = draft_text
    typed_question = st.chat_input('Ask about exercise calories, food calories or protein', max_chars=600,
                                   key='fitness_chat_input', submit_mode='disable')
    question = draft_question or typed_question
    if question and question.strip():
        pending = {'role': 'user', 'text': question.strip()}
        with st.chat_message('user'):
            st.text(pending['text'])
        with st.chat_message('assistant'):
            try:
                recent = [{'role': item['role'], 'text': item['text'][:5000]} for item in messages[-8:]]
                with st.spinner('Estimating…'):
                    answer = call('POST', '/fitness-chat', json={'messages': [*recent, pending], 'weight_kg': weight,
                                                                 'age': age if age is not None else profile_age,
                                                                 'gender': gender, 'use_gemini': use_gemini})
                st.markdown(answer['answer'])
                if answer['source'] == 'gemini':
                    st.caption('Gemini')
                st.session_state['fitness_chat_messages'] = [*messages[-38:], pending,
                    {'role': 'model', 'text': answer['answer'], 'source': answer['source']}]
            except ERRORS as exc:
                st.error(str(exc))


def render_dashboard(base,headers):
    def call(method,route,**kwargs):
        return api_call(base,headers,method,route,**kwargs)
    def load_workout_types():
        return [item['value'] for item in catalog(base, tuple(headers.items()), '/workout-types')['types']]

    tabs = st.tabs(['Goal', 'Goal duration', 'Daily check-in', 'Food log', 'Analytics', 'Workout history', 'Fitness chat', 'Training'],
                   key='tracker_section', on_change='rerun')
    functions = [lambda: show_goal(call), lambda: show_goal_duration(call), lambda: show_daily(call,base,headers),
                 lambda: show_food(call,base,headers), lambda: show_analytics(call), lambda: show_history(call),
                 lambda: show_chat(call), lambda: show_training(call, name_field, load_workout_types)]
    for tab,render in zip(tabs,functions):
        with tab:
            if tab.open:
                render()
