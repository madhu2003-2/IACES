"""Streamlit views for body-fat estimates, progress, and calorie estimate details."""

import altair as alt
import pandas as pd
import requests
import streamlit as st

from iaces.goal_planning import BODY_FAT_AGE_RANGE, MEASUREMENTS, TAPE_FIELDS
from iaces.weee_cardio import WEEE_DATASET_URL, WEEE_SOURCE
from iaces.workout_energy import ACTIVITY_CALORIE_SOURCE


BODY_FAT_METHODS = {'tape': 'Tape measurements', 'bmi': 'BMI equation'}


def show_body_fat(call, name_field, open_analytics):
    method = st.segmented_control('Method', list(BODY_FAT_METHODS.values()), default=BODY_FAT_METHODS['tape'], required=True,
                                  key='fat_method', persist_state='session')
    sex = st.selectbox('Equation input', ('female', 'male'), format_func=str.capitalize, index=None,
                       key='fat_sex', persist_state='session')
    if sex is None:
        st.info('Select the equation input to see the required measurements.')
        return
    tape = method == BODY_FAT_METHODS['tape']
    name = name_field('fat_profile_name', 'Profile name for saving')
    with st.form('body_fat_estimator'):
        columns = st.columns(2 if tape else 3)
        age_col, height_col = columns[:2]
        age = age_col.number_input('Age (years)', *BODY_FAT_AGE_RANGE, value=None, key='fat_age')
        height = height_col.number_input('Height (cm)', 100.0, 250.0, value=None, step=0.1, key='fat_height')
        payload = {'method': 'tape' if tape else 'bmi', 'sex': sex, 'age': age, 'height_cm': height}
        if tape:
            help_text = {
                'neck_cm': 'Measure just below the larynx.',
                'waist_cm': ('Measure at the belly button.' if sex == 'male' else 'Measure at the natural waist, at its narrowest point.'),
                'hip_cm': 'Measure around the fullest part of the hips.',
            }
            for column, field in zip(st.columns(len(TAPE_FIELDS[sex])), TAPE_FIELDS[sex], strict=True):
                low, high = MEASUREMENTS[field]
                label = field.split('_')[0].capitalize() + ' circumference (cm)'
                payload[field] = column.number_input(label, float(low), float(high), value=None, step=0.1,
                                                      key=f'fat_{field}', help=help_text[field])
        else:
            payload['weight_kg'] = columns[2].number_input('Weight (kg)', 20.0, 350.0, value=None, step=0.1, key='fat_weight')
        entry_date = st.date_input('Measurement date', key='fat_entry_date', persist_state='session')
        preview_col, save_col = st.columns(2)
        calculate = preview_col.form_submit_button('Estimate body fat', key='fat_calculate', type='primary')
        save = save_col.form_submit_button('Save body fat estimate', key='fat_save', disabled=not name)

    if calculate or save:
        endpoint = '/body-fat-estimate'
        if save:
            endpoint = '/body-fat-entries'
            payload.update(user_name=name, entry_date=entry_date.isoformat() if entry_date else None)
        try:
            result = call('POST', endpoint, json=payload)
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            st.error(str(exc))
        else:
            st.metric('Estimated body fat', f"{result['body_fat_percent']:.1f}%", border=True)
            st.caption('Individual estimates vary with the equation and measurement technique.')
            if save:
                st.success(f"Saved for {entry_date:%d %b %Y}. Saving again for the same date and method updates the estimate.")
                st.button('View body fat progress', key='fat_open_analytics', on_click=open_analytics,
                          args=('Analytics', name, entry_date))
    if tape:
        st.caption('[Circumference equation reference](https://desmond-doss.tricare.mil/Portals/109/ARN43120-AR_600-9-001-WEB-3.pdf#page=42)')
    else:
        st.caption('[Deurenberg BMI equation](https://pubmed.ncbi.nlm.nih.gov/2043597/)')


def show_body_fat_progress(call, name, dates):
    st.subheader('Body fat progress')
    if not name:
        st.caption('Enter a profile name to see its saved estimates.')
        return
    try:
        entries = call('GET', '/body-fat-entries', params={
            'user_name': name, 'start_date': dates[0].isoformat(), 'end_date': dates[1].isoformat(),
        })['entries']
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        st.warning(str(exc))
        return
    if not entries:
        st.caption('Save a body-fat estimate in Goal, or choose a date range with saved estimates.')
        return
    frame = pd.DataFrame.from_records(entries, columns=['entry_date', 'method', 'body_fat_percent'])
    frame['method'] = frame['method'].map(BODY_FAT_METHODS)
    chart = alt.Chart(frame).mark_line(point=True).encode(
        x=alt.X('entry_date:T', title='Measurement date', scale=alt.Scale(type='utc')),
        y=alt.Y('body_fat_percent:Q', title='Estimated body fat (%)', scale=alt.Scale(zero=True)),
        color=alt.Color('method:N', title='Method'),
        tooltip=[alt.Tooltip('entry_date:N', title='Date'), alt.Tooltip('method:N', title='Method'),
                 alt.Tooltip('body_fat_percent:Q', title='Body fat (%)', format='.1f')],
    ).properties(height=280)
    st.altair_chart(chart, width='stretch', alt='Saved body-fat estimates by date, with separate Tape and BMI series')


def show_calorie_details(entry, *, comparison=False, key):
    source = entry['calorie_source']
    if source not in (WEEE_SOURCE, ACTIVITY_CALORIE_SOURCE):
        return
    duration = entry.get('workout_duration_minutes')
    with st.expander('Calorie estimate details', key=key, on_change='rerun') as panel:
        if not panel.open:
            return
        specs = [('Workout', 'workout_type', ''), ('Body weight', 'weight_kg', ' kg'),
                 ('Average heart rate', 'heart_rate_bpm', ' bpm'), ('Duration', 'workout_duration_minutes', ' min'),
                 ('Age', 'age', ' years')]
        inputs = []
        for label, field, unit in specs:
            value = entry.get(field)
            if value is not None:
                display = f'{value:g}{unit}' if unit else str(value)
                inputs.append({'Input': label, 'Value used': display})
        if inputs:
            st.dataframe(inputs, hide_index=True, alt='Inputs used for this calorie estimate')
        if source == WEEE_SOURCE:
            st.caption('WEEE estimates an energy rate using the selected activity and heart rate relative to an age-based maximum.')
            if comparison:
                st.caption('Generic Cardio uses its own activity range and adjusts it using heart rate and age.')
            if duration is not None and 3.2 <= duration <= 5:
                st.caption('This duration falls within WEEE’s tested range of 3.2–5 minutes.')
            elif duration is not None:
                st.caption(f'FitPredict scales the WEEE rate to {duration:g} minutes. The benchmark covered segments lasting 3.2–5 minutes.')
            st.caption(f'[WEEE study data]({WEEE_DATASET_URL})')
        else:
            st.caption('FitPredict adjusts the reference activity range using average heart rate and age.')
        if duration and entry.get('calories_burned') is not None:
            st.caption(f"Estimated rate of {entry['calories_burned'] / duration:.2f} kcal/min, scaled by duration and including resting energy.")
