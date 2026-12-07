"""Five-section IACES tracker UI; all records and estimates go through its API."""
from datetime import date, timedelta
from typing import Any

import pandas as pd
import requests
import streamlit as st

from iaces.api_client import read_api_json

ERRORS = (requests.RequestException, RuntimeError, ValueError)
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


def name_field(key, label='Name'):
    st.session_state.setdefault(key, st.session_state.get('active_name', ''))
    return st.text_input(label, max_chars=100, key=key, persist_state='session').strip()


def table_and_download(rows, title, key):
    if not rows:
        st.caption(f'No {title.lower()} found.')
        return
    frame = pd.DataFrame.from_records(rows).rename(columns=LABELS)
    st.dataframe(frame, hide_index=True)
    st.download_button('Download '+title.lower(), data=frame.to_csv(index=False).encode('utf-8'),
                       file_name=key+'.csv', mime='text/csv', key='download_'+key)


def show_goal(call):
    st.subheader('Goal')
    name = name_field('goal_name')
    st.caption('One goal per name per day (India time). Saving again updates that day\'s goal.')
    reload_goal = st.button('Load saved goal', key='load_goal')
    if st.session_state.get('goal_owner') != name or reload_goal:
        st.session_state['goal_owner'] = name
        st.session_state['loaded_goal'] = None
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
        save = st.form_submit_button('Save goal', type='primary')
    if save:
        if not name:
            st.error('Enter your name before saving.')
        elif end < start:
            st.error('End date must be on or after start date.')
        else:
            try:
                result = call('PUT','/fitness-profile',json={'user_name':name,'goal':goal,'gender':gender,
                    'age':int(age),'height_cm':float(height),'starting_weight_kg':float(start_weight),
                    'target_weight_kg':float(target_weight),'start_date':start.isoformat(),'end_date':end.isoformat()})
                st.session_state['loaded_goal'] = result['profile']
                st.session_state['active_name'] = name
                for key in ('daily_name','food_name','analytics_name','history_name'):
                    st.session_state[key] = name
                for key in ('analytics_data', 'tracker_history'):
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
            st.caption(f"Planned dates: {profile['start_date']} to {profile['end_date']}. These are your chosen dates.")
        else:
            st.caption('This earlier goal has no dates yet. Add dates and save to update it.')


def set_goal_fields(profile):
    st.session_state.update({
        'goal_kind':profile.get('goal','lose_weight'), 'goal_gender':profile.get('gender','prefer_not_to_say'),
        'goal_age':int(profile.get('age',25)), 'goal_height':float(profile.get('height_cm',170)),
        'goal_start_weight':float(profile.get('starting_weight_kg',70)),
        'goal_target_weight':float(profile.get('target_weight_kg',65)),
        'goal_start_date':as_date(profile.get('start_date'),date.today()),
        'goal_end_date':as_date(profile.get('end_date'),date.today()+timedelta(days=30)),
    })


def set_daily_fields(profile, entry=None):
    entry = entry or {}
    gender = entry.get('gender') or profile.get('gender')
    st.session_state.update({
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


def show_daily(call, base, headers):
    st.subheader('Daily check-in')
    name = name_field('daily_name')
    entry_date = st.date_input('Date', value=date.today(), key='daily_date', persist_state='session')
    try:
        choices = catalog(base, tuple(headers.items()), '/workout-types')
    except ERRORS as exc:
        st.error(str(exc)); return
    st.caption(f"{choices['count']} dataset labels: {choices['named_count']} named workout types and {choices['coded_count']} unnamed exercise codes.")
    named = [x['value'] for x in choices['types'] if x['named']]
    st.caption('Named types: '+', '.join(named)+'. Exercise 1–10 have no activity names in the source data.')
    if st.session_state.get('daily_owner') != name:
        profile = {}
        if name:
            try:
                profile = call('GET','/fitness-profile',params={'user_name':name}).get('profile') or {}
            except ERRORS as exc:
                st.error(str(exc))
        set_daily_fields(profile)
        st.session_state['daily_owner'] = name
        st.session_state.pop('saved_checkin',None)
    if st.button('Load saved check-in', key='load_checkin'):
        try:
            rows = call('GET','/progress',params={'user_name':name})['entries']
            entry = next((row for row in rows if row['entry_date']==entry_date.isoformat()),None)
            if entry:
                if entry.get('workout_duration_minutes') is not None and not 1 <= entry['workout_duration_minutes'] <= 300:
                    st.info('This older duration is outside the model range. Review the duration before saving; the stored record is unchanged.')
                set_daily_fields({},entry)
                st.success('Saved check-in loaded.')
            else:
                st.info('No check-in found for this name and date.')
        except ERRORS as exc:
            st.error(str(exc))
    st.caption('One check-in is stored per name and date. Saving again updates that entry.')
    with st.form('daily_form'):
        first,second = st.columns(2)
        with first:
            age = st.number_input('Age (years)',min_value=10,max_value=100,step=1,key='daily_age', persist_state='session')
            duration = st.number_input('Workout duration (minutes)',min_value=1.,max_value=300.,step=1.,key='daily_duration', persist_state='session')
            workout = st.selectbox('Workout type', options=[item['value'] for item in choices['types']], index=None, key='daily_workout_type', persist_state='session')
        with second:
            weight = st.number_input('Weight (kg)',min_value=20.,max_value=350.,step=.1,key='daily_weight', persist_state='session')
            gender = st.selectbox('Gender',['female','male'],index=None,format_func=str.capitalize,key='daily_gender', persist_state='session')
            heart = st.number_input('Heart rate (bpm)',min_value=30.,max_value=240.,step=1.,key='daily_heart_rate', persist_state='session')
        with st.expander('Optional nutrition and strength details'):
            consumed = st.number_input('Manually logged calories consumed',min_value=0.,max_value=15000.,value=None,key='daily_calories_consumed', persist_state='session')
            protein = st.number_input('Manually logged protein (g)',min_value=0.,max_value=500.,value=None,key='daily_protein_grams', persist_state='session')
            pushups = st.number_input('Push-ups',min_value=0,max_value=5000,value=None,key='daily_pushups', persist_state='session')
            situps = st.number_input('Sit-ups',min_value=0,max_value=5000,value=None,key='daily_situps', persist_state='session')
            st.caption('These optional nutrition totals stay separate from the itemized food log.')
        save = st.form_submit_button('Save and estimate calories',type='primary')
    if save:
        try:
            result = call('POST','/progress',json={'user_name':name,'entry_date':entry_date.isoformat(),
                'age':int(age),'gender':gender,'workout_type':workout,'workout_duration_minutes':float(duration),
                'weight_kg':float(weight),'heart_rate_bpm':float(heart),'calories_consumed':consumed,
                'protein_grams':protein,'pushups':pushups,'situps':situps})
            st.session_state['saved_checkin'] = {'owner':(name,entry_date.isoformat()),**result}
            st.session_state['active_name'] = name
            st.success('Daily check-in and calorie estimate saved.')
        except ERRORS as exc:
            st.error(str(exc))
    saved = st.session_state.get('saved_checkin')
    if saved and saved['owner']==(name,entry_date.isoformat()):
        st.metric('Estimated calories burned',f"{saved['entry']['calories_burned']:.2f} kcal")
        st.caption('Saved estimate for '+entry_date.isoformat()+'.')
        if saved.get('model_inputs')==['duration']:
            st.caption('The current estimate depends on workout duration. Workout type and other details are saved in your check-in.')


def load_food_log(call,name,day):
    result = call('GET','/food-entries',params={'user_name':name,'entry_date':day.isoformat()})
    st.session_state['food_log'] = {'owner':(name,day.isoformat()),**result}


def show_food(call,base,headers):
    st.subheader('Food log')
    day = st.date_input('Date',value=date.today(),key='food_date',persist_state='session')
    diet = st.selectbox('Food type',['veg','non_veg'],format_func=lambda x:'Veg' if x=='veg' else 'Non-veg',
                        key='food_diet',persist_state='session')
    st.caption('Eggs are non-veg. Milk and dairy are veg. Categories use dataset ingredient descriptions; foods with unclear ingredients are excluded from these filters.')
    name = name_field('food_name')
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


def show_analytics(call):
    st.subheader('Analytics')
    name = name_field('analytics_name','Name (leave blank for all profiles)')
    dates = st.date_input('Date range',value=(date.today()-timedelta(days=30),date.today()),key='analytics_dates',persist_state='session')
    if st.button('Refresh analytics',key='refresh_analytics'):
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
    estimated = [row for row in rows if row.get('calorie_source')=='model']
    a,b,c = st.columns(3)
    a.metric('Daily check-ins',len(rows))
    b.metric('Estimated workout calories',f"{sum(float(row['calories_burned'] or 0) for row in estimated):.1f} kcal")
    c.metric('Logged food calories',f"{sum(float(row['calories_kcal']) for row in foods):.1f} kcal")
    st.caption('Workout estimates and food intake are separate totals. Older manually entered calorie values are retained in history.')
    if estimated:
        frame = pd.DataFrame(estimated)
        daily = frame.groupby('entry_date')['calories_burned'].sum().rename('Estimated workout calories')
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
        goals = data.get('goals',[])
        if goals:
            goal = goals[0]
            st.metric('Distance to latest target',f"{abs(float(frame.iloc[-1]['weight_kg'])-float(goal['target_weight_kg'])):.1f} kg")
            st.caption(f"Goal dates: {goal.get('start_date') or 'Not recorded'} to {goal.get('end_date') or 'Not recorded'}")
        strength = frame.set_index('entry_date')[['pushups','situps']]
        if strength.notna().any().any():
            st.line_chart(strength)
    table_and_download(rows,'Daily check-ins','analytics_checkins')


def show_history(call):
    st.subheader('Workout history')
    name = name_field('history_name','Name (leave blank for all profiles)')
    if st.button('Load workout history',key='load_history'):
        try:
            result = call('GET','/history',params={'user_name':name} if name else {})
            st.session_state['tracker_history'] = {'owner':name,**result}
        except ERRORS as exc:
            st.error(str(exc))
    history = st.session_state.get('tracker_history')
    if history and history['owner']==name:
        for key,title in [('goals','Goal history'),('checkins','Daily check-ins'),('foods','Food entries'),('workouts','Earlier calorie predictions')]:
            st.subheader(title)
            table_and_download(history[key],title,'history_'+key)
    else:
        st.caption('Load history to view goals, check-ins, food entries, and earlier predictions.')


def render_dashboard(base,headers):
    def call(method,route,**kwargs):
        return api_call(base,headers,method,route,**kwargs)
    tabs = st.tabs(['Goal','Daily check-in','Food log','Analytics','Workout history'],key='tracker_section',on_change='rerun')
    functions = [lambda:show_goal(call),lambda:show_daily(call,base,headers),lambda:show_food(call,base,headers),
                 lambda:show_analytics(call),lambda:show_history(call)]
    for tab,render in zip(tabs,functions):
        with tab:
            if tab.open:
                render()
