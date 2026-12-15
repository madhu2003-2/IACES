"""Dashboard views for the completed workout log, CSV import, and monthly reports."""

import csv
from hashlib import sha256
from io import StringIO

import requests
import streamlit as st

from iaces.workout_log import CSV_EXAMPLE, CSV_MAX_BYTES


ERRORS = (requests.RequestException, RuntimeError, ValueError)
REPORT_METRICS = (
    ('Workout log', 'Completed workouts', 'logged_workouts', 'sessions'),
    ('Workout log', 'Logged time', 'logged_minutes', 'min'),
    ('Daily check-ins', 'Workout days', 'workout_checkins', 'days'),
    ('Daily check-ins', 'Workout time', 'checkin_minutes', 'min'),
    ('Planner', 'Planned workouts', 'planned_sessions', 'sessions'),
    ('Planner', 'Completed plans', 'completed_sessions', 'sessions'),
    ('Planner', 'Planned time', 'planned_minutes', 'min'),
    ('Planner', 'Actual time', 'completed_minutes', 'min'),
    ('Strength', 'Sets', 'strength_sets', 'sets'),
    ('Strength', 'Lifting volume', 'strength_volume_kg', 'kg'),
)


def _clock(minutes):
    seconds = round(minutes * 60)
    return f'{seconds // 60}:{seconds % 60:02d}'


def _record_table(marks):
    st.dataframe([
        {'Personal record': mark['label'], 'Result': (f"{_clock(mark['value'])} min" if mark['unit'] == 'min'
                                                     else f"{mark['value']:g} {mark['unit']}"), 'Date': mark['date']}
        for mark in marks
    ], hide_index=True, alt='Personal records, results, and dates')


def _table_row(row):
    distance = row['distance_km']
    pace = ''
    if distance and row['workout_type'] == 'Running':
        pace = f"{_clock(row['duration_minutes'] / distance)} min/km"
    elif distance and row['workout_type'] == 'Cycling':
        pace = f"{distance * 60 / row['duration_minutes']:.1f} km/h"
    return {'Date': row['entry_date'], 'Start': row.get('start_time'), 'Activity': row['workout_type'],
            'Minutes': row['duration_minutes'], 'Distance (km)': distance,
            'Avg. heart rate (bpm)': row['heart_rate_bpm'], 'Pace or speed': pace}


def _announce(result):
    if result.get('new_records'):
        st.success('Personal record · ' + ', '.join(result['new_records']))


def _manual_log(call, name, load_activities):
    day = st.date_input('Workout date', key='log_day', persist_state='session')
    if day is None:
        return
    try:
        activities = load_activities()
    except ERRORS as exc:
        st.error(str(exc))
        return
    with st.form('completed_workout_form'):
        first, second, third = st.columns(3)
        activity = first.selectbox('Workout type', activities, index=None, key='log_activity')
        duration = second.number_input('Duration (minutes)', 0.1, 1440.0, 30.0, step=1.0, key='log_minutes')
        start = third.time_input('Start time (optional)', value=None, key='log_start')
        left, right = st.columns(2)
        distance = left.number_input('Distance (km, optional)', 0.001, 1000.0, value=None, step=0.1, key='log_distance')
        heart_rate = right.number_input('Average heart rate (bpm, optional)', 30.0, 240.0, value=None, step=1.0, key='log_hr')
        save = st.form_submit_button('Save workout', key='log_save', type='primary')
    if save:
        try:
            result = call('POST', '/logged-workouts', json={
                'user_name': name, 'date': day.isoformat(), 'start_time': start.isoformat() if start is not None else None,
                'activity': activity, 'duration_minutes': duration, 'distance_km': distance, 'heart_rate_bpm': heart_rate,
            })
        except ERRORS as exc:
            st.error(str(exc))
        else:
            st.success('Workout saved.')
            _announce(result)
    if st.session_state.pop('_log_deleted', False):
        st.success('Workout removed.')
    try:
        rows = call('GET', '/logged-workouts', params={'user_name': name, 'month': day.isoformat()[:7]})['workouts']
    except ERRORS as exc:
        st.error(str(exc))
        return
    st.subheader(day.strftime('Workouts in %B %Y'))
    if not rows:
        st.caption('No workouts logged for this month.')
        return
    st.dataframe([_table_row(row) for row in rows], hide_index=True, alt='Completed workouts for the selected month')
    by_id = {row['log_id']: row for row in rows}
    remove = st.selectbox('Workout to remove', list(by_id), index=None, key='log_remove_id', format_func=lambda key:
                          f"{by_id[key]['entry_date']} · {by_id[key]['workout_type']} · {by_id[key]['duration_minutes']:g} min · #{key}")
    if remove is not None and st.button('Remove workout', key='log_remove'):
        try:
            call('DELETE', f'/logged-workouts/{remove}', params={'user_name': name})
        except ERRORS as exc:
            st.error(str(exc))
        else:
            st.session_state['_log_deleted'] = True
            st.rerun()


def _import_workouts(call, name):
    st.caption('Use a UTF-8 CSV with a date, activity, and duration for each workout. The example shows the optional fields.')
    st.download_button('Download CSV example', CSV_EXAMPLE, file_name='fitpredict-workout-example.csv', mime='text/csv',
                       on_click='ignore', key='workout_csv_example')
    if result := st.session_state.pop('_workout_import_notice', None):
        st.success(f"Imported {result['saved']} workouts. Skipped {result['skipped']} duplicate rows.")
        _announce(result)
    upload = st.file_uploader('Workout CSV', type=['csv'], key='workout_csv_file',
                             help='Up to 500 rows and 48 KiB. Include start times to distinguish identical sessions.')
    if upload is None:
        st.session_state.pop('_workout_import_preview', None)
        return
    contents = upload.getvalue()
    if len(contents) > CSV_MAX_BYTES:
        st.error('This CSV exceeds 48 KiB. Split it into smaller files.')
        return
    owner = name, sha256(contents).hexdigest()
    files = {'file': ('workouts.csv', contents, 'text/csv')}
    if st.button('Preview import', key='workout_csv_preview'):
        st.session_state.pop('_workout_import_preview', None)
        try:
            preview = call('POST', '/workout-import', data={'user_name': name, 'action': 'preview'}, files=files)
        except ERRORS as exc:
            st.error(str(exc))
        else:
            st.session_state['_workout_import_preview'] = (owner, preview)
    cached = st.session_state.get('_workout_import_preview')
    if not cached or cached[0] != owner:
        return
    preview = cached[1]
    if preview['rows']:
        st.dataframe([{'CSV row': row['row'], **_table_row(row), 'Import status': row['status']}
                      for row in preview['rows']], hide_index=True, alt='Workout import preview with duplicate status')
    if preview['errors']:
        st.error('Correct the listed rows and upload the updated file.')
        st.dataframe([{'CSV row': row['row'], 'Problem': row['error']} for row in preview['errors']],
                     hide_index=True, alt='CSV rows that need correction')
    ready = sum(row['status'] == 'Ready' for row in preview['rows'])
    if st.button(f'Import {ready} workouts', key='workout_csv_save', type='primary', disabled=not ready or bool(preview['errors'])):
        try:
            result = call('POST', '/workout-import', data={'user_name': name, 'action': 'save'}, files=files)
        except ERRORS as exc:
            st.error(str(exc))
        else:
            st.session_state['_workout_import_notice'] = result
            st.session_state.pop('_workout_import_preview', None)
            st.rerun()


def show_workout_log(call, name, load_activities):
    views = ('Log workout', 'Import CSV', 'Personal records')
    view = st.segmented_control('Workout log view', views, default=views[0], required=True,
                                key='workout_log_view', persist_state='session')
    if view == views[0]:
        _manual_log(call, name, load_activities)
    elif view == views[1]:
        _import_workouts(call, name)
    else:
        try:
            marks = call('GET', '/logged-workouts', params={'user_name': name})['records']
        except ERRORS as exc:
            st.error(str(exc))
            return
        if marks:
            _record_table(marks)
        else:
            st.info('Log a 5 km run, a ride with distance, or a strength entry with external weight to start tracking records.')


def _report_csv(summary, report):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['Month', 'Section', 'Metric', 'Value', 'Unit', 'Date'])
    for row in summary:
        writer.writerow((report['month'], row['Section'], row['Metric'], row['Value'], row['Unit'], ''))
    for activity in report['activities']:
        for label, field, unit in (('workouts', 'workouts', 'sessions'), ('time', 'minutes', 'min'),
                                   ('distance', 'distance_km', 'km')):
            writer.writerow((report['month'], 'Workout activity', f"Activity {activity['activity']} {label}",
                             activity[field], unit, ''))
    for mark in report['records']:
        writer.writerow((report['month'], 'Personal records', mark['label'], mark['value'], mark['unit'], mark['date']))
    return output.getvalue()


def show_monthly_report(call, name):
    with st.expander('Monthly progress report', key='monthly_training_panel', on_change='rerun') as panel:
        if not panel.open:
            return
        if not name:
            st.info('Enter a profile name to view a monthly report.')
            return
        selected = st.date_input('Any date in the report month', key='monthly_training_date', persist_state='session')
        if selected is None:
            return
        try:
            report = call('GET', '/monthly-training-report', params={'user_name': name, 'month': selected.isoformat()[:7]})
        except ERRORS as exc:
            st.error(str(exc))
            return
        summary = [{'Section': area, 'Metric': label, 'Value': report[key], 'Unit': unit} for area, label, key, unit in REPORT_METRICS]
        st.dataframe(summary, hide_index=True, alt='Monthly workout, planner, and strength totals')
        st.caption('Workout log, Daily check-in, and planner each have their own totals.')
        if report['activities']:
            st.dataframe([{'Activity': row['activity'], 'Workouts': row['workouts'], 'Minutes': row['minutes'],
                           'Distance (km)': row['distance_km']} for row in report['activities']],
                         hide_index=True, alt='Completed workouts by activity')
        if report['records']:
            st.markdown('**Personal records set this month**')
            _record_table(report['records'])
        st.download_button('Download monthly report', _report_csv(summary, report), mime='text/csv',
                           file_name=f"fitpredict-training-{report['month']}.csv", key='monthly_training_download', on_click='ignore')
