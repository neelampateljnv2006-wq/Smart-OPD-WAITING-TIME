# Smart OPD — OPD Patient Waiting Time Prediction & Management System

## Technology Stack
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (7 multipage modules)
- **Backend**: Python Flask REST API
<<<<<<< HEAD
- **Database**: SQLite (`db/smart_opd.db`, created automatically on first run)
=======
- **Database**: SQLite (`db/smart_opd.db`)
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
- **Data Analysis, ML & Visualization**: MATLAB (`matlab/*.m`)

## Project Structure
- `app.py` — Flask server & REST APIs
- `config.py` — Central path and department configuration
- `data/opd_patient_data.csv` — Verified 2,549-record OPD operational dataset
- `data/data_audit_report.json` — Automated audit report & missing-column provenance
- `db/schema.sql` & `db/init_db.py` — SQLite schema & CSV loader
- `matlab/`:
  - `import_opd_data.m`
  - `preprocess_opd.m`
  - `analyze_opd.m`
  - `train_model.m`
  - `predict_waiting_time.m`
  - `evaluate_model.m`
  - `generate_visualizations.m`
  - `run_all_pipeline.m`
- `services/matlab_bridge.py` — Strict MATLAB execution bridge (`matlab -batch`)
- `templates/` — `index.html`, `dashboard.html`, `patients.html`, `queue.html`, `prediction.html`, `doctors.html`, `analytics.html`
- `static/css/styles.css` & `static/js/*.js`

## Running the Application

### 1. Run the MATLAB ML & Visualization Pipeline (Required on a MATLAB workstation)
Open MATLAB and run:
```matlab
cd('matlab')
run_all_pipeline
```
This trains Linear Regression, Regression Tree, Random Forest (`TreeBagger`), and Ensemble Regression (`LSBoost`) on an 80/20 chronological split, saves `matlab/outputs/smart_opd_model.mat` & `model_metrics.json`, and generates all 8 PNG charts into `static/charts/`.

<<<<<<< HEAD
### 2. Start the Web Application (on your laptop)

**Windows:** double-click `start.bat`  **macOS / Linux:** run `./start.sh`
(first run creates a private Python environment, installs the requirements and creates the database).

Or manually:
```powershell
pip install -r requirements.txt
python app.py
```
Open `http://127.0.0.1:5000`. Only your own computer can reach it.

## First sign-in (Head of Hospital)

On the very first start the console prints the Head login once (and saves it to `instance/HEAD_LOGIN.txt`):

```
User name : ADMIN-01
Password  : <random temporary password>
```
Sign in at `/auth.html`; you will be asked to choose your own password. To choose your own ID/password instead run
`python manage.py setup-head`. If you ever forget it: `python manage.py setup-head` again (or `python manage.py reset-password USER_ID` for anyone).

## Who creates whom (one simple flow for everyone)

| Role | Account is created by | What the person receives |
|---|---|---|
| Head of Hospital (admin) | `python manage.py setup-head` | User ID + password |
| Doctors | Head, in **Head Console → Create Account** (or the **Doctors** page) | User ID + temporary password |
| Reception / Pharmacy / Lab | Head, in **Head Console → Create Account** | User ID + temporary password |
| Patients | Doctor / Reception, on **Queue → Issue Unique ID** | Unique ID + temporary password |

Every new account works the same way:

1. The creator sees the **User ID and temporary password once** and can click **Print login slip**.
2. The person signs in at `/auth.html` (User ID, password, captcha).
3. First sign-in: they choose their own password (patients also tick the consent box). That's the whole registration.

A temporary password is valid for 7 days. If it is lost or expired: the Head clicks **Reset password** in the Head Console,
or the desk clicks **New password** next to a patient who has not signed in yet. Passwords need 8+ characters with an uppercase
letter, a lowercase letter and a number.

## Forgot password (e-mailed code)

On **Forgot Password** the user enters their User ID and captcha, taps **E-mail Me a Code**, then enters the
6-digit code (valid 10 minutes, works once) with a new password. A code is only sent if the account has an
e-mail address: the desk can enter it when issuing a patient ID; the Head adds it for doctors and staff (Doctors page,
Head Console, or **Set e-mail** in the user list). The reply is the same for every User ID, so nobody can probe which IDs exist.

* **Laptop / testing:** with no SMTP settings the code is printed in the terminal window running `python app.py`.
* **Real e-mail:** set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (see `.env.example`).
* No e-mail on file? The Head resets the password from the Head Console.

## Head Console (`/admin.html`)

Visible only to the Head: system overview, create staff logins, reset passwords / unlock / new activation codes,
a **read-only database browser** (password hashes are never shown), the audit log and one-click database backup
(saved in `backups/`).

## Live MATLAB link (optional)

```
Patient page -> Flask API -> SQLite (prediction_requests) <- polled every 2 s by the MATLAB desktop app
                                       ^ the answer is written back and shown to the user
```

1. Install/open **desktop MATLAB** on the computer that runs the website (MATLAB Online cannot be linked).
2. In MATLAB, open the project's `matlab` folder and run `run_all_pipeline` once. It trains the model from
   `data/opd_patient_data.csv` and writes `matlab/outputs/smart_opd_model.mat`.
3. Start the website (`python app.py`) once so the secret key file `instance/matlab_worker_key.txt` exists.
4. In MATLAB (current folder `matlab`) run `smart_opd_live_worker`. A small window shows **Connected** and
   every prediction it answers.
5. In the website, sign in as the Head: **Head Console → MATLAB Live Link** shows **Online**, and the top bar shows **MATLAB Live**.

If MATLAB is closed, or does not answer within 6 seconds, the website automatically uses the saved-model path, so it never hangs.
To test the link without MATLAB run `python tools/fake_matlab_worker.py` (answers are labelled "Simulation (live)").
Settings: `SMART_OPD_MATLAB_LIVE=0` switches the link off, `SMART_OPD_MATLAB_WAIT_SECS` changes the 6 s wait, `SMART_OPD_MATLAB_KEY` sets the key yourself.

## Maintenance

```powershell
python manage.py check             # verify the installation
python manage.py list-users        # all logins
python manage.py backup            # copy of the database into ./backups
python -m pytest tests             # run the tests (pip install -r requirements-dev.txt)
```
Settings are optional; see `.env.example` (for example `SMART_OPD_CAPTCHA=0` turns the captcha off).
=======
### 2. Start the Flask Web Application
```powershell
python db\init_db.py
python app.py
```
Then open `http://127.0.0.1:5000` in your browser.
>>>>>>> a59e8c7e996505db53bc4fb2e3197e07c63a45bb
