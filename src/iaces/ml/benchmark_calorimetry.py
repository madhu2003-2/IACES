"""Score the bundled duration-only model on the University of Bath BATH-00248 workbook."""

import argparse
from hashlib import sha256
import json
from math import isfinite, sqrt
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import joblib
import pandas as pd

from iaces.config import PROJECT_ROOT
from iaces.ml.feature_engineering import workout_inputs

DATASET = "https://researchdata.bath.ac.uk/248/"
PAPER = "https://doi.org/10.1371/journal.pone.0171720"
REPORT_PATH = PROJECT_ROOT / "reports" / "independent_calorimetry.json"
MODEL_PATH = PROJECT_ROOT / "deploy" / "workout.joblib"
NS = {"sheet": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
# The five exercise columns contain total Cosmed K4b2 kcal per bout.
PROTOCOL = {
    "AR": ("Stairs", 5),
    "AY": ("Walking", 10),
    "BF": ("Load carriage", 10),
    "BM": ("Cycling", 10),
    "BT": ("Jogging", 10),
}


def read_bouts(path: Path) -> pd.DataFrame:
    """Read the archive workbook without changing or copying participant fields."""
    with ZipFile(path) as workbook:
        strings = [
            "".join(item.itertext())
            for item in ET.fromstring(workbook.read("xl/sharedStrings.xml"))
        ]
        sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
    cells = {}
    for cell in sheet.findall(".//sheet:sheetData/sheet:row/sheet:c", NS):
        value = cell.findtext("sheet:v", namespaces=NS)
        if value is not None:
            cells[cell.attrib["r"]] = strings[int(value)] if cell.get("t") == "s" else value
    if cells.get("A2") != "Participant" or any(cells.get(column + "2") != "Cosmed" for column in PROTOCOL):
        raise ValueError("Use the original BATH-00248 workbook and its Cosmed exercise columns.")

    bouts = []
    for row in range(3, 33):
        if not cells.get(f"A{row}"):
            raise ValueError("Expected 30 participant rows in the BATH-00248 workbook.")
        for column, (activity, duration) in PROTOCOL.items():
            value = cells.get(column + str(row))
            if value in (None, "", "NA"):
                continue
            measured = float(value)
            if not isfinite(measured) or measured <= 0:
                raise ValueError(f"Invalid measured energy in {column}{row}.")
            bouts.append((row, activity, duration, measured))
    return pd.DataFrame(bouts, columns=["subject", "activity", "duration", "measured_kcal"])


def _metrics(bouts: pd.DataFrame) -> dict:
    errors = bouts["prediction_kcal"] - bouts["measured_kcal"]
    return {
        "bouts": len(bouts),
        "participants": int(bouts["subject"].nunique()),
        "measured_mean_kcal": round(float(bouts["measured_kcal"].mean()), 3),
        "predicted_mean_kcal": round(float(bouts["prediction_kcal"].mean()), 3),
        "mae_kcal": round(float(errors.abs().mean()), 3),
        "rmse_kcal": round(sqrt(float(errors.pow(2).mean())), 3),
        "bias_kcal": round(float(errors.mean()), 3),
    }


def evaluate(workbook: Path, model_path: Path = MODEL_PATH) -> dict:
    bouts = read_bouts(workbook)
    if bouts.empty:
        raise ValueError("No measured exercise bouts were found.")
    model = joblib.load(model_path)
    if workout_inputs(model) != ["duration"]:
        raise ValueError("This benchmark requires a duration-only model. The dataset lacks session heart rate.")
    bouts["prediction_kcal"] = model.predict(bouts[["duration"]])
    if not all(isfinite(value) and value >= 0 for value in bouts["prediction_kcal"]):
        raise ValueError("The model returned invalid calorie estimates.")
    return {
        "study": "Chowdhury et al. (2017), University of Bath",
        "dataset": DATASET,
        "paper": PAPER,
        "workbook_sha256": sha256(workbook.read_bytes()).hexdigest(),
        "model_sha256": sha256(model_path.read_bytes()).hexdigest(),
        "overall": _metrics(bouts),
        "by_activity": [
            {"activity": activity, "duration_minutes": int(duration), **_metrics(group)}
            for (activity, duration), group in bouts.groupby(["activity", "duration"], sort=False)
        ],
        "by_duration": [
            {"duration_minutes": int(duration), **_metrics(group)}
            for duration, group in bouts.groupby("duration")
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, help="Original PlosOne dataset.xlsx from BATH-00248")
    parser.add_argument("--output", type=Path, default=REPORT_PATH)
    args = parser.parse_args()
    result = evaluate(args.workbook)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Scored {result['overall']['bouts']} measured bouts. Report: {args.output}")


if __name__ == "__main__":
    main()
