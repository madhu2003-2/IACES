# WEEE running and cycling calorie benchmark

FitPredict uses the WEEE calibration for **Running** and **Cycling** in Daily check-in for ages 19 and up. It estimates gross energy from body weight, average workout heart rate, age, and duration. Analytics shows the comparison in **Running and cycling benchmark**.

## Results

Mean absolute error in kcal per recorded segment. Each test participant and all their segments were held out together. All three methods were scored on the same segments.

| Activity | Segments | Participants | Bundled duration-only model | Generic Cardio | WEEE calibration |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cycling | 31 | 16 | 21.72 | 14.10 | **6.59** |
| Running | 16 | 12 | 12.33 | 11.10 | **10.07** |
| Overall | 47 | 16 | 18.52 | 13.08 | **7.78** |

The calibration reduced pooled MAE by 58.0% compared with the bundled model and by 40.5% compared with generic Cardio. The [machine-readable report](../reports/weee_cardio_benchmark.json) includes RMSE, signed error, duration bins, stage coverage, and file checksums.

## Reference data and evaluation

- Gashi et al. recorded oxygen uptake and heart rate during two cycling stages and two running stages per participant. The benchmark aligns the absolute timestamps in `VO2/DataAverage.csv` to the stage starts in `Study_Information.csv` and joins body weight and age from `Demographics.csv`. [WEEE paper](https://doi.org/10.1038/s41597-022-01643-5) · [WEEE archive, CC BY 4.0](https://zenodo.org/records/6420886)
- Each stage ends at the next recorded stage or five minutes, whichever comes first. The benchmark takes the longest continuous window of valid paired readings within that interval, with a minimum of three minutes. Four stage timestamps failed the timing checks and another 17 stages lacked enough continuous readings. Only four second-stage running segments qualified.
- Reference kcal use the measured oxygen volume over the retained interval and an approximate conversion of 5 kcal per litre of O₂. This estimates gross aerobic energy, including resting energy during the segment. [Oxygen-to-energy conversion](https://pmc.ncbi.nlm.nih.gov/articles/PMC11036223/)
- Ridge regression estimates the weight-normalized calorie rate from activity and heart rate relative to an age-based maximum. It includes an interaction so heart rate can affect running and cycling differently. `alpha=1` is fixed across all folds. The packaged coefficients were fitted to all retained segments after the held-out comparison.

The evaluation covers 3.2–5 minute segments and adults aged 23–41. FitPredict scales the estimated rate by the logged duration. Accuracy on longer workouts, outdoor sessions, and other age groups remains unverified.

## Reproduce

Run this from the project folder with the original ZIP. The script reads the required files directly from the archive. It writes the aggregate report and the small model file to `reports/` and `deploy/` respectively.

```powershell
uv run --locked python -m iaces.ml.benchmark_weee "$env:USERPROFILE\Downloads\dataset.zip"
```
