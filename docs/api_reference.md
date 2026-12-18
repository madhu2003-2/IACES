# API reference

The default URL for local development is `http://127.0.0.1:5001`.

## Private accounts

Set `IACES_ACCOUNT_DATABASE` to a separate SQLite file or use `mysql:fitpredict_ai` with MySQL enabled. `POST /account/register` accepts `username` and `password` and returns HTTP 201 with the username. Passwords must contain 5–128 characters at registration. To obtain a bearer token, sign in separately with the same credentials at `POST /account/login`. Login attempts are rate limited. The token expires after seven days and should be kept outside logs and URLs.

Send `Authorization: Bearer <token>` to the API in account mode. Health, registration, login, and password reset are public. The server derives tracker ownership from the authenticated account. The `user_name` fields in tracker examples apply to local nickname mode and can be omitted when signed in.

The hosted dashboard and the SQLite account mode of the combined launcher can open a guest session. Guests can use the tracker with a temporary SQLite file for their browser session. Account export, deletion, and other account controls require a signed-in account.

| Method and path | Result |
|---|---|
| `GET /account` | Current username |
| `POST /account/logout` | Revoke the current session |
| `POST /account/recovery-code` | Replace the account's recovery code. Send the current `password` with the bearer token. Save the returned `recovery_code` privately. |
| `POST /account/reset-password` | Send `username`, the saved `recovery_code`, and the new `password`. A successful reset consumes the code, revokes all sessions, and keeps the account and its records. |
| `GET /account/export` | JSON attachment with the account's profile, goal history, check-ins, workout estimates, food logs, workout plans, completed workouts, strength entries, saved meals, and body-fat entries |
| `DELETE /account` | Remove the account and its saved records and revoke all sessions. Send the current `password` in the JSON body. |

`POST /account/login` includes `recovery_code` when the account has no unused code. The user can save it at first sign-in or after a successful reset. Store the code outside logs and URLs. Password reset and replacement attempts are rate limited.

## `POST /fitness-assessment`

Estimates the body-performance dataset's A–D category from existing measurements. The result is experimental and is not medical advice, an exercise prescription, a goal-time estimate, or a forecast of improvement. Source protocols and label definitions need confirmation. JSON example:

```json
{
  "age": 30, "gender": "Male", "height_cm": 170, "weight_kg": 70,
  "body_fat_percent": 23, "grip_force_kg": 35, "flexibility_cm": 15,
  "situps": 35, "broad_jump_cm": 180
}
```

The response contains `category`, `holdout_accuracy`, and `disclaimer`. Invalid inputs return 400; a missing model returns 503. Accuracy describes the dataset holdout, not certainty for an individual. See `docs/fitness_assessment_model_card.md`.

## `GET /health`

Returns API readiness and whether a model file is present. This does not load the model into memory.

## `GET /model-info`

Returns the served estimator, `serving_candidate`, active `features`, `evaluation_model`, and overall and per-dataset holdout metrics. For a multi-source run, `source_selected` metrics evaluate the full model-selection procedure. `feature_importance_method` identifies tree impurity fractions or increases in training-sample MAE (kcal) after input permutation.

## `GET /model-benchmark`

Returns the [independent calorimetry report](independent_benchmark.md) for the bundled duration-only artifact. The report includes checksums, counts, MAE, RMSE, and signed error overall, by activity, and by duration.

## `GET /running-cycling-benchmark`

Returns the [WEEE model comparison](weee_benchmark.md) for the bundled duration-only model, generic Cardio, and the WEEE calibration. The report includes participant-held-out MAE, RMSE, signed error, sample counts, and stage coverage.

## `POST /calories`

The response includes `estimated_calories` and `model_inputs`, the raw fields used by the loaded model. This release returns `["duration"]`. The five request fields are still required and can be recorded in workout history.

Request JSON:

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

`user_name` is optional and is used to associate a workout with a name in the optional history store. Numeric ranges are validated by the API. Successful predictions return `200`; invalid payloads return `400`; a missing model returns `503`.

## `GET /workouts?user_name=Alex`

Returns saved workout history if `DATABASE_ENABLED=true`. SQLite can store history locally without a database server; MySQL is also supported when `DATABASE_BACKEND=mysql` and its schema and credentials are configured. Database history is optional and does not block predictions.

## `GET /history?user_name=Alex`

Returns `goals`, `checkins`, `foods`, and `workouts` as separate arrays. Each named record includes `profile_id`, the existing stable `users.user_id`, plus its own log/entry ID. The optional name filter limits all four arrays to the named profile; without a filter all profiles and unnamed workouts are included. Unnamed workouts have a null profile ID. Food entries created before a goal exists still belong to their user ID. Food nutrition estimates and manually entered check-in values are separate and are not added together.

Goal saves keep one snapshot per profile and India calendar day. Saving again the same day updates that snapshot. A saved estimate is included under `plan` on the goal entry. Check-ins update the existing entry for their profile and date.

## `GET /fitness-profile?user_name=Alex`

Returns the saved goal profile for that local profile name. The `profile` value is `null` when the name has no saved goal profile. Requires database storage to be enabled.

## `PUT /fitness-profile`

Creates or updates a goal profile. The target weight must be below the starting weight for `lose_weight`, or above the starting weight for `gain_weight`.

```json
{
  "user_name": "Alex",
  "goal": "lose_weight",
  "gender": "prefer_not_to_say",
  "age": 25,
  "height_cm": 170,
  "starting_weight_kg": 80,
  "target_weight_kg": 72,
  "start_date": "2026-11-24",
  "end_date": "2026-12-24"
}
```

`start_date` and `end_date` are required ISO dates. End must be on or after start. Earlier saved profiles may have null dates until updated.

Accepted gender values: `female`, `male`, `other`, `prefer_not_to_say`.

## `POST /goal-plan`

Previews estimates without saving. Send the same fields as `PUT /fitness-profile` with a `planning` object. The `activity_level` value is `mostly_sitting`, `light_activity`, `moderate_activity`, or `high_activity`. Optional tape fields are `neck_cm` and `waist_cm`, plus `hip_cm` for the female equation. If leaving those fields out, the estimate uses BMI, age, and sex. Estimates are available for supported adult profiles with a male or female equation input.

The `plan` contains `body_fat_percent`, `body_fat_method`, `energy_method`, `minimum_days`, and `maximum_days`. Include `duration_days` within that range to receive `end_date` and `totals` for `day`, `week`, `month` (30 days), and `goal`. Each totals object has `burn_kcal`, `intake_kcal`, `balance_kcal` (intake minus burn), and `protein_g`. Send the same `planning` object to `PUT /fitness-profile` to persist the estimates. Flask computes values from the inputs and uses the calculated end date when a duration is selected.

## `POST /fitness-chat`

Send `messages` containing one to nine alternating `{ "role": "user", "text": "…" }` and `{ "role": "model", "text": "…" }` entries, beginning and ending with `user`. Keep recent turns so follow-up inputs can complete the original question. For a Daily check-in estimate, give a workout type from the tracker, weight, average workout heart rate, duration, and age. Optional top-level `weight_kg`, `age`, and `gender` supply defaults. Workout details stated in the question take priority. Ages 10–18 also need the gender input for the earlier model. Chat returns the same estimate as `POST /progress` for the same inputs without saving a check-in. `use_gemini: true` allows a fallback using recent chat messages when the server has `GEMINI_API_KEY`. The response contains `answer` and `source` (`local` or `gemini`).

## `GET /progress?user_name=Alex`

Returns up to 730 dated progress entries, newest first, when database storage is enabled. Include `entry_date=YYYY-MM-DD` to look up a particular day. A goal profile must exist before the API can save a check-in.

## `GET /weekly-progress?user_name=Alex&end_date=2026-11-24`

Returns seven calendar days ending on `end_date`, which defaults to the server's current date. The summary includes daily weights with missing days preserved, the difference between the first and last recorded weights, total workout minutes, and the number of dated check-ins including rest days. Goal progress uses the latest recorded weight in the week on or after the current goal's start date.

## `POST /progress`

Every check-in requires an existing goal profile and the fields `user_name`, `entry_date` (ISO date), and `weight_kg` (20–350). Both check-in types accept optional `calories_consumed` and `protein_grams`.

To log a **rest day**, send `rest_day: true`. The API records the weight and nutrition, returns `model_inputs: []` and `calorie_source: "rest_day"`, and clears any workout fields and calorie estimate previously saved for that date.

For a **workout check-in**, omit `rest_day` or send `false`. Also include `age` (10–100 whole years), `workout_duration_minutes` (1–300), `heart_rate_bpm` (30–240), and `workout_type` from `/workout-types`. You can also include `pushups` and `situps`. For ages 10–18, send `gender` as `male` or `female`. For ages 19 and up, you can omit `gender` or send `null`.

For ages 19 and up, enter the **average** workout heart rate. Running and Cycling use the WEEE calibration and store `calorie_source="weee_cardio_v1"`. The remaining adult workout types use `calorie_source="activity_met_v1"`, with a general conditioning range for unnamed exercise codes. Both methods estimate total energy during the session, including resting energy, and return `model_inputs: ["workout_type", "weight", "heart_rate", "duration", "age"]`. For ages 10–18, the earlier trained model is used and the response identifies its actual inputs. Standalone `POST /calories` serves the trained model separately.

The server computes the estimate and ignores client-supplied `calories_burned`. Saving again updates the existing entry for that name and date. A failed estimate leaves the entry as it was. Activity estimates above the storage limit of 5,000 kcal return HTTP 400.

```json
{"user_name":"Alex","entry_date":"2026-11-24","age":25,"weight_kg":70,"workout_duration_minutes":45,"workout_type":"Cardio","heart_rate_bpm":130}
```

## `GET /workout-types`

Returns `types` (objects with `value`, `named`, and dataset `sources`), `count`, `named_count`, and `coded_count`. The bundled catalog offers six named types (Cardio, Cycling, HIIT, Running, Strength, Yoga) and ten unnamed Exercise 1–10 codes. Returns `503` if neither local datasets nor the packaged catalog are available.

In local nickname mode the profile name is a local identifier. Use account mode for private, authenticated history.

## `GET /foods?q=chicken`

Searches the local FoodData Central survey CSV files. Without `diet_type`, queries shorter than two characters return an empty list and search returns up to 25 results. With `diet_type=veg` or `non_veg`, an empty query returns all categorized foods (up to 10,000); optional `q` narrows results. The response includes `count`, catalog `counts`, and each food's `diet_type` and `diet_basis`. Eggs count as non-veg, dairy as veg unless animal ingredients are present. Unclear recipe descriptions remain unclassified and are excluded from category filters. Results include `fdc_id`, description, calorie and protein values per 100 g, and available gram weights for portions. The API returns `503` when the required local food tables cannot be found or read.

## `POST /food-entries`

Estimates nutrition from the server's local catalog and saves the result for a profile/date. Send `user_name`, `entry_date` (`YYYY-MM-DD`), `fdc_id`, and `amount_g`. The new UI also sends `diet_type` (`veg`/`non_veg`). The server verifies it against the food catalog and rejects a mismatch with `400`; omitted categories are accepted for older clients and resolved by the server. The saved entry includes the resolved category. The API calculates calories and protein itself; client-supplied nutrition totals are not accepted. Database storage must be enabled.

```json
{
  "user_name": "Alex",
  "entry_date": "2026-11-14",
  "fdc_id": 2705384,
  "amount_g": 200
}
```

The result contains estimated kcal and protein grams. Values are scaled from the food's per-100-g nutrient values using the entered grams. Catalog values are averages and may differ from a prepared meal.

## `GET /food-entries?user_name=Alex&entry_date=2026-11-14`

Returns that date's saved foods and summed estimated kcal/protein. If `entry_date` is omitted, the current date is used. Requires database storage to be enabled.

## `DELETE /food-entries/<entry_id>?user_name=Alex`

Removes one food log item belonging to that local profile. Requires database storage to be enabled.

The FoodData Central data is a reference lookup, not training data for workout calorie or goal-duration models. It does not supply personalized nutrition targets or a prediction of time to reach a weight goal.

## Training and saved meals

History endpoints use the signed-in account in account mode. In local mode, send `user_name` in the JSON body for writes and in the query string for reads or deletes.

| Endpoint | Result or required fields |
|---|---|
| `GET /training-week?date=YYYY-MM-DD` | Returns the Monday–Sunday schedule containing the selected date, strength entries, planned and completed sessions, and weekly minutes and volume. Omit `date` for the current week. |
| `POST /workout-plans` | Creates a plan with `entry_date`, `workout_type`, and `planned_minutes`. Several plans can share a date. |
| `PATCH /workout-plans/<plan_id>` | Sets `completed_minutes` to the actual workout minutes. Send `null` to reopen the plan. |
| `DELETE /workout-plans/<plan_id>` | Removes a planned workout. |
| `POST /strength-entries` | Records `entry_date`, `exercise`, `set_count`, `reps_per_set`, and `load_kg`. Use zero external load for bodyweight exercises. |
| `DELETE /strength-entries/<strength_id>` | Removes a strength entry. |
| `GET /saved-meals` | Returns each saved meal with its items and nutrition totals per saved serving. |
| `POST /saved-meals` | Saves a `meal_name` and 1–30 owned `food_entry_ids` as a reusable serving. |
| `POST /saved-meals/<meal_id>/log` | Adds the saved items to `entry_date`, scaled by `servings` from 0.25 to 10. All meal items are written together. |
| `DELETE /saved-meals/<meal_id>` | Removes a template. Previously logged meals remain in the food log. |
| `POST /calorie-preview` | Compares the WEEE and generic Cardio estimates. Send `workout_type` (`Running` or `Cycling`), `age` (19–100), `weight` (kg), `duration` (minutes), and `heart_rate` (average bpm). The result is a preview. |
| `GET /logged-workouts?month=YYYY-MM` | Returns workout log entries for the requested month and all-time personal records. |
| `POST /logged-workouts` | Saves a completed workout with `date`, `activity`, and `duration_minutes`. Optional fields are `start_time`, `distance_km`, and `heart_rate_bpm`. An exact normalized duplicate returns `409`. |
| `DELETE /logged-workouts/<log_id>` | Removes a completed workout from the owner's log. |
| `POST /workout-import` | Multipart upload with `file`, `action` (`preview` or `save`), and `user_name` in local mode. Preview returns per-row statuses and errors. Save skips normalized duplicates and requires all remaining rows to validate. |
| `GET /monthly-training-report?month=YYYY-MM` | Reports completed workouts, workout check-ins, planned and actual minutes, strength volume, and personal records for the month. Each source has separate totals. |
| `POST /body-fat-estimate` | Previews body-fat percentage without saving it. Send `method` (`bmi` or `tape`), `sex` (`male` or `female`), `age` (18–78), and `height_cm`. Add `weight_kg` for BMI, or `neck_cm` and `waist_cm` for tape. The female tape equation also requires `hip_cm`. |
| `POST /body-fat-entries` | Uses the estimate inputs and an `entry_date` to calculate and save the percentage and method. A repeat save updates the same profile, date, and method. |
| `GET /body-fat-entries` | Returns the profile's saved estimates. Pass both `start_date` and `end_date` to limit results to that date range. |
