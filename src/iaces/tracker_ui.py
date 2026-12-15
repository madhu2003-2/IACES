"""Streamlit views for training tools and saved meals."""

from datetime import date, timedelta

import requests
import streamlit as st

from iaces.body_tools_ui import show_calorie_details
from iaces.weee_cardio import WEEE_ACTIVITIES
from iaces.workout_energy import MIN_ADULT_REFERENCE_AGE
from iaces.workout_ui import show_workout_log


ERRORS = (requests.RequestException, RuntimeError, ValueError)
PLANNER_FLASH = '_planner_notice'
STRENGTH_FLASH = '_strength_notice'
MEAL_FLASH = '_meal_notice'


def _show_notice(key):
    if message := st.session_state.pop(key, None):
        st.success(message)


def _submit(call, method, path, notice_key, notice, **kwargs):
    try:
        result = call(method, path, **kwargs)
    except ERRORS as exc:
        st.error(str(exc))
        return
    marks = result.get('new_records', [])
    st.session_state[notice_key] = notice + (' Personal record · ' + ', '.join(marks) if marks else '')
    st.rerun()


def _week_planner(call, name, day, week, load_workout_types):
    _show_notice(PLANNER_FLASH)
    plans = week['plans']
    with st.container(horizontal=True):
        st.metric('Sessions completed', f"{week['completed_sessions']} / {week['planned_sessions']}", border=True)
        st.metric('Planned minutes', f"{week['planned_minutes']:g}", border=True)
        st.metric('Actual minutes', f"{week['completed_minutes']:g}", border=True)

    calendar = []
    start = date.fromisoformat(week['week_start'])
    end = date.fromisoformat(week['week_end'])
    for offset in range((end - start).days + 1):
        calendar_day = start + timedelta(days=offset)
        day_label = calendar_day.strftime('%a, %d %b')
        scheduled = [plan for plan in plans if plan['entry_date'] == calendar_day.isoformat()]
        for plan in scheduled:
            actual = plan['completed_minutes']
            calendar.append({'Day': day_label, 'Workout': plan['workout_type'],
                             'Planned (min)': plan['planned_minutes'], 'Actual (min)': actual,
                             'Status': 'Complete' if actual is not None else 'Planned'})
        if not scheduled:
            calendar.append({'Day': day_label, 'Workout': '—', 'Planned (min)': None, 'Actual (min)': None, 'Status': '—'})
    st.dataframe(calendar, hide_index=True, alt='Weekly workout calendar with planned and completed minutes')

    try:
        activities = load_workout_types()
    except ERRORS as exc:
        st.warning(str(exc))
        activities = []
    with st.form('plan_new_workout'):
        st.subheader('Plan a workout')
        activity_col, minutes_col = st.columns(2)
        activity = activity_col.selectbox('Workout type', activities, key='plan_activity', index=None)
        minutes = minutes_col.number_input('Planned minutes', 1.0, 300.0, 30.0, step=1.0, key='plan_minutes')
        if st.form_submit_button('Add to planner', key='plan_add', type='primary', disabled=not activities):
            _submit(call, 'POST', '/workout-plans', PLANNER_FLASH, 'Workout added to the week.', json={
                'user_name': name, 'entry_date': day.isoformat(), 'workout_type': activity, 'planned_minutes': minutes,
            })

    if not plans:
        return
    by_id = {row['plan_id']: row for row in plans}
    selection = st.selectbox('Update a planned workout', list(by_id), index=None, key='plan_edit_id',
                             format_func=lambda item: f"{by_id[item]['entry_date']} · {by_id[item]['workout_type']} · "
                                                      f"{by_id[item]['planned_minutes']:g} min · #{item}")
    if selection is None:
        return
    plan = by_id[selection]
    path = f'/workout-plans/{selection}'
    with st.form(f'plan_finish_{selection}'):
        actual = plan['completed_minutes']
        minutes = st.number_input('Actual minutes', 1.0, 300.0, float(actual or plan['planned_minutes']),
                                  step=1.0, key=f'plan_actual_{selection}')
        finish, reopen, remove = st.columns(3)
        if finish.form_submit_button('Save actual minutes', key='plan_finish', type='primary'):
            _submit(call, 'PATCH', path, PLANNER_FLASH, 'Actual workout time saved.',
                    json={'user_name': name, 'completed_minutes': minutes})
        if reopen.form_submit_button('Reopen workout', key='plan_reopen', disabled=actual is None):
            _submit(call, 'PATCH', path, PLANNER_FLASH, 'Workout reopened.',
                    json={'user_name': name, 'completed_minutes': None})
        if remove.form_submit_button('Remove from planner', key='plan_remove'):
            _submit(call, 'DELETE', path, PLANNER_FLASH, 'Workout removed.', params={'user_name': name})


def _strength_tracker(call, name, day, week):
    _show_notice(STRENGTH_FLASH)
    entries = week['strength_entries']
    with st.container(horizontal=True):
        st.metric('Weekly training volume', f"{week['strength_volume_kg']:,.2f} kg", border=True,
                  help='For each entry, multiply sets by reps per set by external load, then add the entries.')
        st.metric('Sets this week', sum(entry['set_count'] for entry in entries), border=True)
    if entries:
        st.dataframe([
            {'Date': entry['entry_date'], 'Exercise': entry['exercise'], 'Sets': entry['set_count'],
             'Reps per set': entry['reps_per_set'], 'Load (kg)': entry['load_kg'], 'Volume (kg)': entry['volume_kg']}
            for entry in entries
        ], hide_index=True, alt='Weekly strength entries with volume for each exercise')

    with st.form('strength_entry'):
        st.subheader('Log sets')
        exercise = st.text_input('Exercise', max_chars=100, key='strength_exercise', placeholder='e.g. Goblet squat')
        a, b, c = st.columns(3)
        sets = a.number_input('Sets', 1, 100, 3, key='strength_sets')
        reps = b.number_input('Reps per set', 1, 200, 8, key='strength_reps')
        load = c.number_input('Load per rep (kg)', 0.0, 1000.0, 0.0, step=0.5, key='strength_load',
                              help='Use zero for bodyweight-only sets. They count toward weekly sets.')
        if st.form_submit_button('Save strength entry', key='strength_save', type='primary'):
            _submit(call, 'POST', '/strength-entries', STRENGTH_FLASH, 'Strength entry saved.', json={
                'user_name': name, 'entry_date': day.isoformat(), 'exercise': exercise,
                'set_count': sets, 'reps_per_set': reps, 'load_kg': load,
            })
    if entries:
        by_id = {entry['strength_id']: entry for entry in entries}
        selection = st.selectbox('Remove a strength entry', list(by_id), key='strength_delete_id', index=None,
                                 format_func=lambda item: f"{by_id[item]['entry_date']} · {by_id[item]['exercise']} · "
                                                          f"{by_id[item]['set_count']} sets · #{item}")
        if selection is not None and st.button('Remove entry', key='strength_remove'):
            _submit(call, 'DELETE', f'/strength-entries/{selection}', STRENGTH_FLASH, 'Strength entry removed.',
                    params={'user_name': name})


def _calorie_sandbox(call):
    with st.form('calorie_sandbox_form'):
        st.subheader('Compare calorie estimates')
        activity = st.segmented_control('Workout', WEEE_ACTIVITIES, default='Running', required=True, key='sandbox_activity')
        age_col, weight_col, duration_col, heart_col = st.columns(4)
        age = age_col.number_input('Age (years)', MIN_ADULT_REFERENCE_AGE, 100, 30, key='sandbox_age')
        weight = weight_col.number_input('Body weight (kg)', 20.0, 350.0, 70.0, step=0.5, key='sandbox_weight')
        duration = duration_col.number_input('Duration (minutes)', 1.0, 300.0, 30.0, step=1.0, key='sandbox_duration')
        heart_rate = heart_col.number_input('Average heart rate (bpm)', 30.0, 240.0, 130.0, step=1.0, key='sandbox_heart')
        compared = st.form_submit_button('Compare estimates', key='sandbox_compare', type='primary')

    if compared:
        st.session_state.pop('sandbox_result', None)
        inputs = dict(workout_type=activity, age=age, weight=weight, duration=duration, heart_rate=heart_rate)
        try:
            result = call('POST', '/calorie-preview', json=inputs)
        except ERRORS as exc:
            st.error(str(exc))
        else:
            st.session_state['sandbox_result'] = {'inputs': inputs, 'estimates': result['estimates']}
    if last := st.session_state.get('sandbox_result'):
        # A previous running session may still hold the old preview shape after a reload.
        if not isinstance(last, dict):
            st.session_state.pop('sandbox_result', None)
            return
        inputs, estimates = last['inputs'], last['estimates']
        activity, duration = inputs['workout_type'], inputs['duration']
        st.caption(f'{activity} · {duration:g} minutes')
        weee = estimates['weee']['kcal']
        cardio = estimates['cardio']['kcal']
        with st.container(horizontal=True):
            st.metric('WEEE calibration', f'{weee:,.2f} kcal', border=True)
            st.metric('Generic Cardio', f'{cardio:,.2f} kcal', border=True)
            st.metric('WEEE minus generic', f'{weee - cardio:+,.2f} kcal', border=True)
        show_calorie_details({'calorie_source': estimates['weee']['source'], 'workout_type': activity,
                              'workout_duration_minutes': duration, 'weight_kg': inputs['weight'], 'age': inputs['age'],
                              'heart_rate_bpm': inputs['heart_rate'], 'calories_burned': weee},
                             comparison=True, key='sandbox_calorie_details')


def show_training(call, name_field, load_workout_types):
    st.subheader('Training')
    options = ('Workout planner', 'Strength tracker', 'Calorie sandbox', 'Workout log')
    section = st.segmented_control('Training tool', options, default=options[0], required=True,
                                   key='training_view', persist_state='session')
    if section == options[2]:
        _calorie_sandbox(call)
        return
    name = name_field('training_name')
    if not name:
        st.info('Enter a profile name to save and view training records.')
        return
    if section == options[3]:
        show_workout_log(call, name, load_workout_types)
        return
    day = st.date_input('Workout date', key='plan_date' if section == options[0] else 'strength_date', persist_state='session')
    if day is None:
        return
    try:
        week = call('GET', '/training-week', params={'user_name': name, 'date': day.isoformat()})
    except ERRORS as exc:
        st.error(str(exc))
        return
    start, end = (date.fromisoformat(week[field]) for field in ('week_start', 'week_end'))
    st.caption(f'Week of {start:%d %b %Y} – {end:%d %b %Y}')
    if section == options[0]:
        _week_planner(call, name, day, week, load_workout_types)
    else:
        _strength_tracker(call, name, day, week)


def show_saved_meals(call, name, day):
    if not name or day is None:
        st.info('Enter a profile name and select a date to use saved meals.')
        return
    _show_notice(MEAL_FLASH)
    day_text = day.isoformat()
    params = {'user_name': name}
    try:
        meals = call('GET', '/saved-meals', params=params)['meals']
        food_log = call('GET', '/food-entries', params={**params, 'entry_date': day_text})
    except ERRORS as exc:
        st.error(str(exc))
        return
    st.session_state['food_log'] = {'owner': (name, day_text), **food_log}

    if meals:
        by_id = {meal['meal_id']: meal for meal in meals}
        selection = st.selectbox('Saved meal', list(by_id), key='meal_selection',
                                 format_func=lambda item: f"{by_id[item]['meal_name']} · {by_id[item]['calories_kcal']:g} kcal")
        meal = by_id[selection]
        servings = st.number_input('Servings to log', 0.25, 10.0, 1.0, step=0.25, key=f'meal_servings_{selection}',
                                   help='One serving is the combined amount of all items you saved in this meal.')
        preview = [
            {'Food': item['food_description'], 'Amount (g)': round(item['amount_g'] * servings, 2),
             'Calories (kcal)': round(item['calories_kcal'] * servings, 2), 'Protein (g)': round(item['protein_g'] * servings, 2)}
            for item in meal['items']
        ]
        with st.container(horizontal=True):
            st.metric('Meal calories', f"{sum(item['Calories (kcal)'] for item in preview):,.2f} kcal", border=True)
            st.metric('Meal protein', f"{sum(item['Protein (g)'] for item in preview):,.2f} g", border=True)
        st.dataframe(preview, hide_index=True, alt='Saved meal items scaled to the selected serving size')
        log, remove = st.columns(2)
        if log.button('Log meal', key='meal_log', type='primary'):
            _submit(call, 'POST', f'/saved-meals/{selection}/log', MEAL_FLASH, 'Meal added to the food log.',
                    json={**params, 'entry_date': day_text, 'servings': servings})
        if remove.button('Remove saved meal', key='meal_remove'):
            _submit(call, 'DELETE', f'/saved-meals/{selection}', MEAL_FLASH, 'Saved meal removed.', params=params)

    food_items = {item['entry_id']: item for item in food_log['entries']}
    if not food_items:
        st.info('Log foods for this date to save them as a reusable meal.')
        return
    with st.form('meal_create_form'):
        st.subheader('Save a meal from this day')
        meal_name = st.text_input('Meal name', max_chars=100, key='meal_name', placeholder='e.g. Oats and yogurt')
        food_ids = st.multiselect('Food log items', list(food_items), max_selections=30, key='meal_source_ids',
                                  format_func=lambda item: f"{food_items[item]['food_description']} · "
                                                           f"{food_items[item]['amount_g']:g} g")
        if st.form_submit_button('Save meal', key='meal_save', type='primary'):
            _submit(call, 'POST', '/saved-meals', MEAL_FLASH, 'Meal saved for reuse.',
                    json={**params, 'meal_name': meal_name, 'food_entry_ids': food_ids})
