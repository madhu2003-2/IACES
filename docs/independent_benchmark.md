# Independent workout calorie benchmark

The bundled duration-only model was evaluated on 150 measured bouts from 30 adults in the University of Bath study by Chowdhury and colleagues. The workbook gives total energy per bout from the Cosmed K4b2 indirect calorimeter. The evaluation uses its five exercise columns and keeps the original protocol durations. It runs the shipped artifact with no refit or calibration. [Study methods](https://doi.org/10.1371/journal.pone.0171720) · [BATH-00248 workbook](https://researchdata.bath.ac.uk/248/)

| Activity | Minutes | Bouts | MAE (kcal) | Mean signed error (kcal) |
|---|---:|---:|---:|---:|
| Stairs | 5 | 30 | 7.95 | +6.24 |
| Walking | 10 | 30 | 43.24 | +43.24 |
| Load carriage | 10 | 30 | 35.33 | +35.33 |
| Cycling | 10 | 30 | 14.57 | +10.06 |
| Jogging | 10 | 30 | 19.67 | −14.60 |
| Overall | | 150 | 24.15 | +16.05 |

MAE is the average absolute error per bout. Positive signed error means the model overestimated energy use. The duration groups have MAE of 7.95 kcal for the 30 five-minute bouts and 28.20 kcal for the 120 ten-minute bouts. The five-minute group contains only stairs, so the duration comparison also reflects activity mix. Each participant contributed multiple bouts.

These results apply to the bundled `/calories` model and the study's short laboratory bouts. The model gives the same estimate for activities of the same duration, while the measurements vary by activity. The original project training sources have incomplete provenance.

Download **PlosOne dataset.xlsx** from the [data archive](https://researchdata.bath.ac.uk/248/) and run the scorer from the project directory.

```powershell
uv run python -m iaces.ml.benchmark_calorimetry "C:\path\to\PlosOne dataset.xlsx"
```

The scorer reads the original worksheet and writes the [aggregate JSON report](../reports/independent_calorimetry.json), including source and model checksums. The repo stores aggregate metrics. The source workbook stays local.
