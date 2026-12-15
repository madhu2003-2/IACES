"""Workout choices from the project's datasets and activity-specific calibration."""
import csv
import json
from functools import lru_cache

from iaces.config import PROJECT_ROOT
from iaces.weee_cardio import WEEE_ACTIVITIES


class WorkoutCatalogUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def workout_catalog():
    found = {}
    for directory in (PROJECT_ROOT/'data/processed', PROJECT_ROOT/'data/raw'):
        for path in sorted(directory.glob('*.csv')):
            with path.open(encoding='utf-8-sig', newline='') as handle:
                reader = csv.DictReader(handle)
                columns = [name for name in ('Workout_Type', 'Exercise') if name in (reader.fieldnames or [])]
                if not columns:
                    continue
                for row in reader:
                    for column in columns:
                        value = row[column].strip()
                        if value:
                            found.setdefault(value, set()).add(path.name)
    if not found:
        snapshot = PROJECT_ROOT/'deploy/workout_types.json'
        if not snapshot.is_file():
            raise WorkoutCatalogUnavailable('Workout choices are unavailable. Restore the workout datasets or catalog snapshot.')
        data = json.loads(snapshot.read_text(encoding='utf-8'))
        found = {item['value']: set(item['sources']) for item in data['types']}
    for activity in WEEE_ACTIVITIES:
        found.setdefault(activity, set()).add('WEEE')

    def key(value):
        numbered = value.startswith('Exercise ') and value[9:].isdigit()
        return (1, int(value[9:])) if numbered else (0, value.casefold())
    types = [{'value':value, 'named':not (value.startswith('Exercise ') and value[9:].isdigit()),
              'sources':sorted(found[value])} for value in sorted(found, key=key)]
    return {'types':types,'count':len(types),'named_count':sum(1 for item in types if item['named']),
            'coded_count':sum(not item['named'] for item in types)}
