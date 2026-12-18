# FitPredict AI — IACES

[Open the live FitPredict AI app on Railway](https://iaces-fitpredict-production.up.railway.app/)

FitPredict AI is an end-to-end machine-learning application for workout calorie estimation and fitness progress tracking. A Streamlit dashboard sends validated requests to a Flask API, which calls a saved Scikit-learn pipeline. SQLite or MySQL stores workout history, goal profiles, dated progress entries, and food logs. The app also exposes model evaluation metrics and global feature importance for transparency.

Adult Daily check-in estimates workout calories using activity type, body weight, average workout heart rate, duration, and age. The standalone `/calories` endpoint serves the experimental model trained on three CSVs with 19,837 sessions. The bundled artifact estimates about 8.44 kcal per minute, and its measured errors vary substantially by dataset. [Read both methods in the model card](docs/model_card.md).

## Deploy the portfolio demo on Render

1. Sign in to Render and open [Deploy IACES](https://render.com/deploy?repo=https%3A%2F%2Fgithub.com%2Fmadhu2003-2%2FIACES).
2. Choose your workspace. If prompted, connect GitHub and select `madhu2003-2/IACES`, branch `main`. Use the root `render.yaml` and give the Blueprint a name such as `iaces`.
3. Review the single **Free** web service, `iaces-fitpredict`, and click **Deploy Blueprint**. The configuration supplies the Python version and build and start commands.
4. Open the service, wait for **Live**, and click the displayed `onrender.com` URL. This is the link to share. If a build fails, open the deploy log to see the first error.
5. In **Goal**, save a goal with a nickname and dates. Open **Daily check-in**, select a workout type, enter weight, duration and average heart rate, and click **Save and estimate calories**. For example, Cardio at age 25, 70 kg, 130 bpm and 45 minutes yields 328.08 kcal. Try **Food log**, then **Analytics** and **Workout history** to view the saved entries.

The public URL serves Streamlit. Flask runs privately inside the same service. Each browser session gets a separate temporary SQLite database. Download your progress CSV before closing or refreshing the tab. The local two-window workflow below continues to support persistent SQLite or MySQL history.

The build installs dependencies from `uv.lock` and downloads five verified nutrition and ingredient tables from the [USDA FNDDS October 2024 release](https://fdc.nal.usda.gov/download-datasets/). The 739-byte fitted workout model and its evaluation metadata ship in `deploy/`; the training datasets, personal logs and Windows virtual environment stay local. The experimental fitness assessment endpoint is part of the local API.

Free services can sleep after 15 minutes of inactivity. A later visit can take about a minute to wake the app. [Render free-service details](https://render.com/docs/free)

### Enable private accounts

Set these values in the local `.env`, then restart Flask and Streamlit. Create an account from the dashboard. The account database stores each person's goal, check-ins, workouts, and food log across sessions. Use the account menu to download your history as JSON or delete your account and its saved records.

```dotenv
DATABASE_BACKEND=sqlite
IACES_ACCOUNT_DATABASE=database/accounts.sqlite3
```

Private mode starts with a separate SQLite file. Existing local history remains available in the original database by clearing `IACES_ACCOUNT_DATABASE`. Chat remains scoped to the current browser session.

Save the one-time recovery code shown after your first sign-in. If you forget your password, select **Forgot password** and enter your username, saved code, and new password. The reset keeps your history and signs you out on all devices. Sign in with your new password to receive a fresh code. You can also replace your code from **Account → Recovery code** while signed in.

To store private accounts in the local MySQL database, set `IACES_ACCOUNT_DATABASE=mysql:fitpredict_ai` with `DATABASE_BACKEND=mysql` and `DATABASE_ENABLED=true`. Apply `database/schema.sql` first to create the tracker tables. FitPredict creates the supporting account tables on startup using `database/accounts_mysql.sql`. A MySQL schema containing accounts requires sign-in for tracker access. Older nickname records stay in the database under their original profile IDs.

For hosted SQLite accounts, set `IACES_ACCOUNT_DATABASE` to an absolute path on a persistent volume and run a single service instance. On Render, choose a paid web service with a [persistent disk](https://render.com/docs/disks). The free Blueprint serves the temporary session demo. Account deletion removes records from the active database. Existing backups follow the operator's retention policy.

### Hosted MySQL on Railway

Add a private MySQL service to the Railway project. Set the app's `DB_HOST`, `DB_PORT`, `DB_USER`, and `DB_PASSWORD` to references to that service's `MYSQLHOST`, `MYSQLPORT`, `MYSQLUSER`, and `MYSQLPASSWORD`. Set `DB_NAME=fitpredict_ai`, `DATABASE_BACKEND=mysql`, and `IACES_ACCOUNT_DATABASE=mysql:fitpredict_ai`.

When moving an existing SQLite installation, set `IACES_MYSQL_MIGRATION_SOURCE=/data/accounts.sqlite3` on the app service. Keep the original volume mounted while the first MySQL deployment starts. The migration copies accounts and their saved history in a transaction, checks the row counts, and records completion in MySQL so a restart can safely skip the copy. For a fresh MySQL installation, apply the schema scripts to the target database instead. Guest sessions continue to use temporary SQLite files.

Use `railway connect MySQL --tunnel-only` from the linked project to open an encrypted local tunnel. In Workbench, use the tunnel's local host and port with the connection details shown by the CLI. Open the `fitpredict_ai` schema and query the `accounts` table for usernames.

## Running a fresh clone

From a PowerShell window, clone the repository and enter its folder:

```powershell
git clone https://github.com/madhu2003-2/IACES.git
Set-Location IACES
uv sync
Copy-Item .env.example .env
```

The public repository contains source code, the database schema, a Postman collection, aggregate evaluation results and the fitted demo calorie model. To train your own local predictor, place compatible workout CSVs in `data/processed/` and run the training and evaluation commands below. To serve the bundled predictor locally, set `FITPREDICT_MODEL_PATH=deploy/workout.joblib` and `FITPREDICT_MANIFEST_PATH=deploy/workout_manifest.json` in your local `.env`. For food search, run `uv run python deploy/prepare_food.py` or install the reference files described below.

## What is in this project

- `data/processed/`: workout datasets and additional research files. Training automatically selects CSVs whose columns match the workout-calorie schema and skips unrelated CSVs.
- `notebooks/eda_and_model_experiment.ipynb`: optional dataset inspection and charts; it does not train a model.
- `src/iaces/ml/`: column normalization, multi-source model training, source-aware evaluation, and reporting commands.
- `src/iaces/api/`: Flask endpoints for health, calorie predictions, food search/logging, workout history, goal profiles, and progress entries.
- `src/iaces/nutrition.py`: local FoodData Central search and per-portion calorie/protein estimates.
- `frontend/streamlit_app.py`: dashboard for calorie prediction, nutrition logging, workout analytics, workout history, and goal progress tracking.
- `database/schema.sql`: MySQL tables for user names, workout history, goal profiles, progress entries, and food logs. SQLite creates its tables automatically.
- `postman/FitPredict_API_Collection.json`: requests and response assertions for manual API checks.
- `docs/api_reference.md`: endpoint and payload documentation.
- `docs/model_card.md`: evaluation protocol, measured results, intended use, and limitations.
- `docs/nutrition_model_card.md`: separate FNDDS nutrition-model results and limits.
- `docs/data_provenance.md`: dataset attribution and licensing notes.
- `docs/resume.md`: accurate project bullets you can adapt for your resume.
- `reports/`: generated metrics and comparison files appear here after you run training/evaluation.

## Architecture

```mermaid
flowchart LR
    CSV[Workout CSV] --> Prep[Canonicalize and preprocess]
    Prep --> Train[Select model using held-out training sources]
    Train --> Artifact[Joblib pipeline]
    UI[Streamlit dashboard] -->|HTTP JSON| API[Flask API]
    API --> Validate[Input validation]
    Validate --> Artifact
    Artifact --> API
    API -->|History, goals, progress, and food logs| DB[(SQLite or MySQL)]
    API -->|Nutrition lookup| FDC[Local FoodData Central CSVs]
    API -->|Prediction and model info| UI
```

## Dataset choice and limits

The three local files contain 19,837 rows total. Their schemas can be normalized to the app's shared inputs—gender, age, weight, workout duration, and heart rate—and calorie target. The training code converts `Session_Duration (hours)` to minutes and leaves unrelated columns out of the current model. It records source row counts, file hashes, and source columns in the training manifest.

The sources have notably different duration and calorie distributions, and local source and license metadata are missing. Multi-file training therefore uses leave-one-dataset-out evaluation: it trains and tunes on the other selected files, then scores the excluded file. This measures transfer between these files; it does not verify that their labels were collected the same way or establish performance on new people or devices. Confirm source and license details before redistributing the data or making performance claims. See [data provenance notes](docs/data_provenance.md). The app does not present estimates as medical measurements.

The nested FoodData Central survey export is a nutrition reference catalog, not a workout-model training dataset. Leave the four CSV tables together in their downloaded folder under `data/processed/` (or `data/raw/`); the API discovers them on the first food search. The app reads `food.csv`, `food_nutrient.csv`, `food_portion.csv`, and `nutrient.csv` to search foods and estimate calories and protein for logged gram amounts or listed serving sizes. The calorie estimate uses nutrient number 208 and protein uses nutrient number 203, both per 100 g edible portion. This lookup does not predict daily nutrition needs or goal completion time. To train the workout model, run the training command above on compatible workout calorie CSVs; the FoodData Central folder is not used as a training input.

### Train a separate FNDDS nutrition model

FNDDS can also train a separate experimental model to estimate **calories and protein per 100 g** from a food's description and category. It does not train the workout-calorie or weight-goal model. The script holds out identical normalized food descriptions together, compares against a category-median baseline, and writes its model and metrics separately so it cannot replace the workout model:

```powershell
.\.venv\Scripts\python.exe -m iaces.ml.train_nutrition_model --data-dir ".\data\processed\FoodData_Central_survey_food_csv_2024-10-31\FoodData_Central_survey_food_csv_2024-10-31"
```

The artifact is saved to `models/fndds_nutrition_estimator.joblib`; evaluation and holdout predictions go to `reports/fndds_nutrition/`. The run used 5,431 foods with both targets and held out 1,087 descriptions. On that holdout, energy predictions scored MAE 41.93 kcal/100 g, RMSE 63.26, R² 0.8009; protein scored MAE 2.21 g/100 g, RMSE 3.51, R² 0.7883. The text model's RMSE/R² beat a category-median baseline, while its MAE was slightly worse for both targets. The food logger continues to use recorded catalog values when an exact food is available, because those are the source labels rather than estimates from the text model. See [nutrition model card](docs/nutrition_model_card.md).

## Current evaluation snapshot

Each workout CSV was held out in turn. The training procedure selected its model using only the other files. MAE is the average absolute difference between an estimate and the recorded calorie value. Lower is better.

| Held-out sessions | Model-selection procedure MAE | Fixed duration-only model MAE | Random forest MAE |
|---|---:|---:|---:|
| All 19,837 sessions | 83.07 kcal | 89.56 kcal | 236.99 kcal |
| 15,000 short workouts | 36.26 kcal | 55.05 kcal | 218.99 kcal |
| 3,864 exercise records | 182.74 kcal | 143.11 kcal | 216.33 kcal |
| 973 gym sessions | 408.91 kcal | 408.91 kcal | 596.47 kcal |

The model-selection procedure reduced pooled MAE by 64.9% compared with the random forest and by 7.2% compared with the fixed duration-only model. The bundled model uses duration alone. Its fixed-model benchmark had 89.56 kcal pooled MAE and 202.35 kcal MAE when each dataset received equal weight. The large gym-session error and unverified label definitions limit individual use. These are development benchmarks on the same three files used to improve the project. See [the model card](docs/model_card.md) for the evaluation protocol and limitations.

The bundled model was also evaluated on 150 exercise bouts with indirect calorimetry from the University of Bath. Mean absolute error was 24.15 kcal per bout. The [independent benchmark](docs/independent_benchmark.md) includes the activity and duration results and the command to reproduce them.

Running and Cycling in Daily check-in use an adult calibration fitted to WEEE oxygen-consumption data. Its participant-held-out mean absolute error was 7.78 kcal across 47 short segments, compared with 13.08 for generic Cardio and 18.52 for the bundled duration-only model. Find the comparison in **Analytics → Running and cycling benchmark** or view the [WEEE method and results](docs/weee_benchmark.md).

## 1. Install dependencies

Open PowerShell and run:

```powershell
uv sync
Copy-Item .env.example .env
```

`uv sync` installs the project and its dependencies into the project environment. You can run the commands below with `uv run`; a separate activation step is not needed.

## 2. Inspect the dataset (optional)

Open `notebooks/eda_and_model_experiment.ipynb` in Jupyter or VS Code and run the inspection cells yourself. They display schema, missing values, duplicates, summary statistics, distributions, and correlations. The notebook does not fit or evaluate models.

## 3. Train and compare models

By default, training reads compatible workout-calorie CSV files from `data/processed`:

```powershell
uv run python -m iaces.ml.train_model
```

The trainer skips files without the workout-calorie schema. For each excluded dataset, it compares a training-median baseline, a duration-only model, a duration-and-heart-rate model, linear regression, decision tree, gradient boosting and a tuned Random Forest. It chooses the candidate with the lowest average validation MAE on the remaining files, then scores that choice on the excluded file. The final fit repeats selection on all sources and saves the winner to `models/calorie_prediction_pipeline.joblib`. The fold choices, predictions and source hashes are saved in `reports/`.

To train on just one CSV and retain the original random holdout workflow, pass its path:

```powershell
uv run python -m iaces.ml.train_model --data .\data\processed\calories.csv
```

You can also pass an explicit list after `--data`. Each file must have equivalent gender, age, weight, duration, heart-rate, and calorie columns. `Session_Duration (hours)` is converted to minutes; missing required columns are reported instead of guessed.

## 4. Evaluate the holdout predictions

After training, run:

```powershell
uv run python -m iaces.ml.evaluate_model --predictions .\reports\model_holdout_predictions.csv
```

This reports MAE, MSE, RMSE, and R² overall and by held-out dataset into `reports/model_metrics.json`, `reports/model_comparison.csv`, and `reports/model_source_comparison.csv`. These are measured results from your run; do not replace them with example numbers.

## 5. Start the API and dashboard

From the project folder, run one command in PowerShell.

```powershell
uv run --locked python -m iaces.launch
```

The launcher selects free localhost ports for Flask and Streamlit, connects the dashboard to that Flask instance, and uses your existing database settings. Streamlit prints the dashboard URL and opens it in your browser unless headless mode is enabled. Keep this terminal open while you use the app. Press **Ctrl+C** there to stop both servers.

### Run the servers separately

Use two PowerShell windows, both in the cloned project folder. `uv run` selects the project environment.

Window 1 — Flask API:

```powershell
uv run python -m iaces.api.app
```

The default address is `http://127.0.0.1:5001`. Check `GET /health`; its `service` field is `iaces-api`. Before training, the API reports that the model is unavailable; after training it reports `model_available: true`.

Window 2 — Streamlit dashboard:

```powershell
uv run streamlit run .\frontend\streamlit_app.py --server.port 8502
```

Open the dashboard at `http://127.0.0.1:8502`. Its **Flask API address** must point
to the backend at `http://127.0.0.1:5001`, not to the dashboard port. The dashboard
reads `FITPREDICT_API_URL` from this project's `.env`; process environment values
take precedence. Restart the relevant service after changing its settings.

For an existing local `.env`, keep these connection settings together:

```dotenv
FLASK_PORT=5001
FITPREDICT_API_URL=http://127.0.0.1:5001
```

The dashboard calls the Flask API and does not load the model directly. If a
different API or a web page responds, **Check API** reports the address problem
instead of suggesting model training or showing a JSON parser error.

## 6. Enable workout history (optional)

For local use, SQLite is the easiest option and does not require a database server. In `.env`, set:

```dotenv
DATABASE_ENABLED=true
DATABASE_BACKEND=sqlite
DATABASE_PATH=database/fitpredict_history.sqlite3
```

Restart the Flask API. The SQLite file and tables are created automatically when the API first saves or loads workout history. Save a daily check-in, then open the dashboard's **Workout history** tab and select **Load workout history**. Predictions made while history was disabled were not stored.

Workout history shows separate goal profile, daily check-in, food, and workout prediction logs. Named entries use the same profile ID; unnamed workout predictions have no profile ID. Saving a goal adds a snapshot to the goal log. Existing profiles receive one initial snapshot when the updated app first connects to the database. Previous overwritten goal versions cannot be recovered. Check-ins and foods are linked to the profile, not to a particular version of a goal; manually entered nutrition and food-log estimates remain separate.

For MySQL, FitPredict creates the tracker tables on first use when the database account can create tables. An administrator can also apply the updated `database/schema.sql`. SQLite creates the tables automatically.

MySQL remains supported. Set `DATABASE_BACKEND=mysql`, configure `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, and `DB_NAME`, then run `database/schema.sql` in MySQL Workbench or the MySQL command line before restarting Flask.

Never commit `.env`, a real database password, or the local SQLite history file.

## 7. Record a goal and daily progress

The dashboard has eight sections:

1. **Goal** saves a weight-loss or weight-gain goal with dates. Select **Include body-fat and duration estimates** to save the estimates with the profile. **Goal → Body fat estimate** opens with **Tape measurements** selected and offers **BMI equation** as an option. Choose **Save body fat estimate** to record the percentage, method, and measurement date in your profile’s history. Saving again for the same date and method updates that entry. Tape uses waist and neck circumference, plus hip circumference for the female equation. For the male equation, measure at the navel. For the female equation, measure at the narrowest part of the waist.
2. **Goal duration** lets you choose a number of days from the app's estimated planning minimum to its displayed maximum. Review and save average daily energy use, food calories, the difference between them, and protein. The table includes 7-day totals, 30-day totals, and the full duration. The selected number of days sets the goal end date.
3. **Daily check-in** loads the saved weight, workout, and nutrition for the selected name and date. Choose **Rest day** to record weight and optional calories and protein. Choose **Save and estimate calories** after entering workout details to save a workout check-in. Saving again replaces that day's entry. The page shows saved goal targets for covered dates and reads nutrition totals from Food log, with manually entered totals available when that log is empty. Rest days count in Analytics and are labeled in Workout history.
4. **Food log** looks up foods by Veg or Non-veg category and records calories and protein for a portion. In **Saved meals**, choose food log items from the selected day to save them as one reusable serving. Change the number of servings to preview calories and protein, then choose **Log meal** to add all the items to the selected date.
5. **Analytics** shows workout, weight, and nutrition totals for the selected date range. For a named profile, **Weekly progress** uses seven days ending on the selected end date. **Body fat progress** plots saved estimates within the selected dates, with separate series for Tape and BMI. **Monthly progress report** previews and downloads a CSV with workout log totals, daily workout check-ins, planned and actual minutes, lifting volume, and the month's personal records. Each workout source has its own totals. Open **Independent calorie benchmark** to see the bundled model's error by activity and duration.
6. **Workout history** lists and exports goal, check-in, food, and earlier workout records. Goal history includes the saved body-fat and duration estimates and the calorie and protein targets.
7. **Fitness chat** answers common questions with local calculations. For a Daily check-in estimate, give the workout type, weight, average heart rate, minutes, and age. Chat can use the active profile’s age or ask for missing inputs. The example `Cardio, 70 kg, 130 bpm, 45 minutes, age 25` gives the same 328.08 kcal as Daily check-in. Other activity questions, such as a run with a distance and pace, can still use the separate local activity calculator. For meals, give a measured portion per food. Choose an example to edit before sending.
8. **Training** includes the **Workout planner**, **Strength tracker**, **Calorie sandbox**, and **Workout log**. The planner compares Monday–Sunday planned sessions and minutes with the actual minutes you enter. The strength tracker totals your weekly sets and external lifting volume (`sets × reps per set × load`). The sandbox compares WEEE and generic Cardio, with the inputs and tested duration range under **Calorie estimate details**. The workout log accepts completed workouts manually or through **Import CSV** and tracks fastest logged 5K, longest ride, and heaviest external load per exercise.

### Import completed workouts

Open **Training → Workout log → Import CSV** and download the example. Use a comma-separated UTF-8 file with `date`, `activity`, and `duration_minutes` or `duration_seconds`. Optional fields are `start_time`, `distance_km` or `distance_miles`, and `heart_rate_bpm`. Use ISO dates (`YYYY-MM-DD`) and a time such as `07:30`. Preview the file before importing. Fix the rows marked with errors, and existing or repeated workouts will be skipped automatically when you save. Workouts with identical normalized inputs match as duplicates, so give similar sessions distinct start times. Each import supports 500 rows and a file size of 48 KiB.

### Goal planner assumptions

FitPredict estimates body fat using the [legacy military tape equations](https://desmond-doss.tricare.mil/Portals/109/ARN43120-AR_600-9-001-WEB-3.pdf#page=42) or the [Deurenberg BMI equation](https://pubmed.ncbi.nlm.nih.gov/2043597/). The goal planner estimates resting energy with the [Mifflin equations](https://pubmed.ncbi.nlm.nih.gov/2305711/). With tape measurements it uses estimated fat-free mass. With the BMI fallback it uses weight, height, age, and sex directly. The planner averages estimated energy use at the start and target weights with the selected activity level.

The timing calculation is a simplified planning scenario. It uses 7,700 kcal per kilogram of weight change, daily adjustment limits of 500 kcal for loss and 300 kcal for gain, and minimum intake of 1,200 kcal for females and 1,500 kcal for males. Protein is estimated at 1.2 g per kg of starting weight per day. These values are app assumptions and individual energy needs and weight changes vary. The planner supports adults aged 18–78 with starting and target BMI from 18.5 to 49. Choose manual dates if an automated plan is unsuitable. [NIDDK Body Weight Planner](https://www.niddk.nih.gov/bwp) · [Calorie targets](https://www.jacc.org/doi/10.1016/j.jacc.2013.11.004) · [Protein reference](https://pubmed.ncbi.nlm.nih.gov/25926512/)

### Connect the optional Gemini fallback

Set `GEMINI_API_KEY` in the API server's local `.env` or its hosting environment, then restart Flask. Get the key in [Google AI Studio](https://aistudio.google.com/apikey). Set `IACES_GEMINI_MODEL` if your account uses a different supported model. Enable the Gemini checkbox in **Fitness chat** to send recent chat turns to Google only when the local calculator has no answer. Profile and food logs are not attached to the request. The chatbot uses the [Adult Compendium of Physical Activities](https://pacompendium.com/adult-compendium/), USDA FoodData Central, and the Freedom sunflower oil label for supported local answers.

The local datasets contain **14 workout labels**: Cardio, HIIT, Strength, Yoga, and Exercise 1–10. The ten exercise codes have no activity names in their source data and are shown as-is. `GET /workout-types` reads actual dataset columns; `deploy/workout_types.json` is a dataset-derived fallback for deployments without training CSVs.

Adult check-ins use MET ranges from the [Adult Compendium](https://pacompendium.com/conditioning-exercise/). Weight and duration scale the estimate, and average heart rate and age adjust intensity within the chosen activity range. The result includes resting energy over the workout minutes. The unnamed exercise codes use the general conditioning range. Ages 10–18 use the existing trained model. Analytics identifies estimates from each method in the workout trend. The activity-based method has no FitPredict accuracy benchmark against individually measured energy expenditure.

Food categories are inferred conservatively from food and recipe ingredient descriptions in the October 2024 FoodData Central export, including `input_food.csv`. Foods with unclear ingredients are counted as unclassified and excluded from Veg/Non-veg lists. Categories are not official vegetarian certifications. Nutrition values are catalog estimates, not personalized targets.

Existing databases gain nullable columns automatically. Older records remain readable; missing historic dates, workout details, and food categories remain blank rather than being invented. SQLite is migrated locally; existing MySQL installations require permission to add columns. Back up existing history before upgrading. The profile name is a local label, not a sign-in account.

## API reference

- `GET /health` — API and model readiness.
- `GET /model-info` — model version, evaluation protocol, overall and per-dataset metrics, and global feature importance.
- `POST /calories` — JSON fields: `age`, `gender` (`Male` or `Female`), `weight` (kg), `duration` (minutes), `heart_rate` (bpm), and optional `user_name`.
- `GET /workouts?user_name=...` — saved history when database storage is enabled.
- `GET /fitness-profile?user_name=...` and `PUT /fitness-profile` — read or save a goal profile.
- `GET /workout-types` — dataset-derived workout labels and counts.
- `GET /progress?user_name=...` and `POST /progress` — read or save a daily workout or rest-day check-in.
- `GET /foods?diet_type=veg` or `non_veg` — list all foods in that category; optional `q` filters descriptions. Legacy unfiltered search requires at least two characters.
- `POST /food-entries`, `GET /food-entries?user_name=...&entry_date=YYYY-MM-DD`, and `DELETE /food-entries/<id>?user_name=...` — estimate, save, list, and remove food-log entries. Database storage must be enabled.

Example request:

```json
{
  "age": 25,
  "gender": "Male",
  "weight": 70,
  "duration": 45,
  "heart_rate": 130,
  "user_name": "Alex"
}
```

The API returns HTTP 503 from `/calories` until a trained model artifact exists. Invalid request values return HTTP 400.

## Run the automated tests

```powershell
uv sync --locked
$env:FITPREDICT_MODEL_PATH = 'deploy/workout.joblib'
uv run --no-sync python -m unittest discover -s tests -v
```

The tests use the bundled workout model, a synthetic food catalog, and temporary SQLite databases. GitHub Actions runs the same suite for pushes and pull requests targeting `main`.

## Before sharing the project

- Confirm and document the dataset source and license.
- Run training and evaluation yourself; preserve the generated metrics and report them honestly.
- Run the Postman collection against your local API if you want to verify the API behavior.
- Avoid presenting calorie estimates as medical measurements.

## Resume summary

See [resume-ready project bullets](docs/resume.md). Keep the reported score tied to its dataset and holdout protocol, and describe the source data only after verifying its provenance and license.
