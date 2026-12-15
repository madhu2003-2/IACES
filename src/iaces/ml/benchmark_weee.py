"""Fit and benchmark FitPredict's running and cycling calibration from the WEEE ZIP."""

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import file_digest
from io import TextIOWrapper
import json
from math import isfinite, sqrt
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.model_selection import LeaveOneGroupOut

from iaces.config import PROJECT_ROOT
from iaces.ml.feature_engineering import workout_inputs
from iaces.ml.predict import load_model
from iaces.weee_cardio import (
    WEEE_ACTIVITIES, WEEE_DATASET_URL, WEEE_MODEL_PATH, WEEE_REPORT_PATH, WEEE_SOURCE,
    CardioCalibration, cardio_features,
)
from iaces.workout_energy import MIN_ADULT_REFERENCE_AGE, estimate_workout_energy


BASELINE_MODEL_PATH = PROJECT_ROOT / 'deploy' / 'workout.joblib'
STAGES = ('Cycle1', 'Cycle2', 'Run1', 'Run2')
SECOND = timedelta(seconds=1)
MIN_SECONDS, MAX_SECONDS = 180, 300
KCAL_PER_LITRE_OXYGEN = 5.0
RIDGE_ALPHA = 1.0


@dataclass(frozen=True)
class Bout:
    participant: str
    activity: str
    stage: str
    age: int
    weight_kg: float
    heart_rate: float
    seconds: int
    reference_kcal: float

    @property
    def minutes(self) -> float:
        return self.seconds / 60

    def workout(self) -> dict:
        return dict(workout_type=self.activity, weight_kg=self.weight_kg, age=self.age,
                    average_heart_rate=self.heart_rate, duration_minutes=self.minutes)


def csv_rows(archive: ZipFile, member: str) -> list[dict[str, str]]:
    with TextIOWrapper(archive.open(member), encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def read_samples(rows):
    samples = {}
    for row in rows:
        try:
            oxygen = float(row['VO2[mL/min]'])
            heart_rate = float(row['HR[bpm]'])
        except (TypeError, ValueError):
            continue
        if isfinite(oxygen) and oxygen > 0 and 40 <= heart_rate <= 240:
            timestamp = datetime.fromisoformat(row['Time'])
            if timestamp in samples:
                raise ValueError('The WEEE oxygen file contains duplicate timestamps.')
            samples[timestamp] = (oxygen, heart_rate)
    return samples


def longest_window(samples, start, end):
    """Return the earliest longest uninterrupted run of paired one-second readings."""
    longest, current = [], []
    timestamp = start
    while timestamp < end:
        if timestamp in samples:
            current.append(samples[timestamp])
            if len(current) > len(longest):
                longest = current
        else:
            current = []
        timestamp += SECOND
    return longest


def read_bouts(path: Path) -> tuple[list[Bout], dict]:
    bouts, stage_counts = [], {stage: {'retained': 0, 'invalid_timing': 0, 'insufficient_samples': 0}
                              for stage in STAGES}
    with ZipFile(path) as archive:
        demographics = {row['Participant']: row for row in csv_rows(archive, 'dataset/Demographics.csv')}
        study_rows = csv_rows(archive, 'dataset/Study_Information.csv')
        for study in study_rows:
            participant = study['Participant']
            profile = demographics[participant]
            age, weight = int(profile['Age']), float(profile['Weight'])
            if not MIN_ADULT_REFERENCE_AGE <= age <= 100 or not 20 <= weight <= 350:
                raise ValueError('Expected adult demographics in the original WEEE ZIP.')
            samples = read_samples(csv_rows(archive, f'dataset/{participant}/VO2/DataAverage.csv'))
            standing = datetime.fromisoformat(study['Start_Stand'])
            starts = [datetime.fromisoformat(study[f'Start_{stage}']) for stage in STAGES]
            for index, (stage, start) in enumerate(zip(STAGES, starts, strict=True)):
                end = start + timedelta(seconds=MAX_SECONDS)
                if index + 1 < len(starts):
                    end = min(end, starts[index + 1])
                if start <= standing or end <= start:
                    stage_counts[stage]['invalid_timing'] += 1
                    continue
                window = longest_window(samples, start, end)
                if len(window) < MIN_SECONDS:
                    stage_counts[stage]['insufficient_samples'] += 1
                    continue
                oxygen, heart_rates = zip(*window)
                reference = fmean(oxygen) * KCAL_PER_LITRE_OXYGEN / 1000 * len(window) / 60
                activity = 'Cycling' if stage.startswith('Cycle') else 'Running'
                bouts.append(Bout(participant, activity, stage, age, weight, fmean(heart_rates), len(window), reference))
                stage_counts[stage]['retained'] += 1
    return bouts, {'participants_in_archive': len(study_rows), 'by_stage': stage_counts}


def fit(bouts) -> CardioCalibration:
    features = [cardio_features(bout.activity, bout.heart_rate, bout.age) for bout in bouts]
    target = [100 * bout.reference_kcal / (bout.weight_kg * bout.minutes) for bout in bouts]
    ridge = Ridge(alpha=RIDGE_ALPHA).fit(features, target)
    return CardioCalibration(float(ridge.intercept_), tuple(map(float, ridge.coef_)))


def metrics(bouts, predictions, indices) -> dict:
    return {
        'bouts': len(indices),
        'participants': len({bouts[index].participant for index in indices}),
        'models': {name: error_metrics([values[index] - bouts[index].reference_kcal for index in indices])
                   for name, values in predictions.items()},
    }


def error_metrics(errors) -> dict:
    return {
        'mae_kcal': round(fmean(map(abs, errors)), 3),
        'rmse_kcal': round(sqrt(fmean(error**2 for error in errors)), 3),
        'bias_kcal': round(fmean(errors), 3),
    }


def sha256_file(path: Path) -> str:
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def evaluate(archive: Path) -> tuple[dict, dict]:
    bouts, coverage = read_bouts(archive)
    groups = [bout.participant for bout in bouts]
    if len(set(groups)) < 2 or {bout.activity for bout in bouts} != set(WEEE_ACTIVITIES):
        raise ValueError('WEEE must include running and cycling data from multiple participants.')

    baseline = load_model(str(BASELINE_MODEL_PATH))
    if workout_inputs(baseline) != ['duration']:
        raise ValueError('Expected the bundled duration-only FitPredict predictor.')
    bundled = [round(float(value), 2) for value in baseline.predict(pd.DataFrame({'duration': [b.minutes for b in bouts]}))]
    generic = [estimate_workout_energy(**(bout.workout() | {'workout_type': 'Cardio'})) for bout in bouts]
    calibrated = [0.] * len(bouts)
    for train, test in LeaveOneGroupOut().split(bouts, groups=groups):
        model = fit([bouts[index] for index in train])
        for index in test:
            calibrated[index] = model.estimate(**bouts[index].workout())
    predictions = {'bundled_duration_only': bundled, 'generic_cardio': generic, WEEE_SOURCE: calibrated}

    deployment = fit(bouts)
    model = {'version': WEEE_SOURCE, 'intercept': deployment.intercept, 'coefficients': deployment.coefficients}
    coverage['retained_duration_minutes'] = [round(min(b.minutes for b in bouts), 3), max(b.minutes for b in bouts)]
    report = {
        'dataset': WEEE_DATASET_URL,
        'paper': 'https://doi.org/10.1038/s41597-022-01643-5',
        'license': 'CC BY 4.0',
        'archive_sha256': sha256_file(archive),
        'bundled_model_sha256': sha256_file(BASELINE_MODEL_PATH),
        'evaluation': 'Leave one participant out. All bouts from the test participant are withheld from fitting.',
        'reference': 'Gross kcal from measured oxygen uptake at 5 kcal per litre of O2.',
        'ridge_alpha': RIDGE_ALPHA,
        'coverage': coverage,
        'overall': metrics(bouts, predictions, list(range(len(bouts)))),
        'by_activity': [
            {'activity': activity, **metrics(bouts, predictions, [i for i, b in enumerate(bouts) if b.activity == activity])}
            for activity in WEEE_ACTIVITIES
        ],
        'by_duration': [
            {'duration': label, **metrics(bouts, predictions, indices)}
            for label, indices in (
                ('3 to under 5 minutes', [i for i, b in enumerate(bouts) if b.seconds < MAX_SECONDS]),
                ('5 minutes', [i for i, b in enumerate(bouts) if b.seconds == MAX_SECONDS]),
            ) if indices
        ],
    }
    return model, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='Original WEEE dataset.zip from Zenodo 6420886')
    parser.add_argument('--model-output', type=Path, default=WEEE_MODEL_PATH)
    parser.add_argument('--report-output', type=Path, default=WEEE_REPORT_PATH)
    args = parser.parse_args()
    model, report = evaluate(args.archive)
    for path, data in ((args.model_output, model), (args.report_output, report)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    overall = report['overall']
    print(f"Scored {overall['bouts']} WEEE segments from {overall['participants']} held-out participants.")


if __name__ == '__main__':
    main()
