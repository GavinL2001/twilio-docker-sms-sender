import csv, io, os, re, secrets, sqlite3, threading, time
from pathlib import Path
import requests
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

DATA = Path(os.getenv("DATA_DIR", "/data"))
DB = DATA / "app.db"
SID = os.environ["TWILIO_ACCOUNT_SID"]
TOKEN = os.environ["TWILIO_AUTH_TOKEN"]
FROM = os.getenv("TWILIO_FROM_NUMBER", "")
SERVICE = os.getenv("TWILIO_MESSAGING_SERVICE_SID", "")
CC = os.getenv("DEFAULT_COUNTRY_CODE") or "1"
if not (FROM or SERVICE):
    raise SystemExit("Set TWILIO_FROM_NUMBER or TWILIO_MESSAGING_SERVICE_SID")

def connect():
    db = sqlite3.connect(DB, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db

DATA.mkdir(parents=True, exist_ok=True)
with connect() as c:
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS admin(id INTEGER PRIMARY KEY CHECK(id=1), hash TEXT);
    CREATE TABLE IF NOT EXISTS grp(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS number(id INTEGER PRIMARY KEY, group_id INTEGER REFERENCES grp ON DELETE CASCADE, phone TEXT, UNIQUE(group_id, phone));
    CREATE TABLE IF NOT EXISTS template(id INTEGER PRIMARY KEY, name TEXT UNIQUE, body TEXT);
    CREATE TABLE IF NOT EXISTS job(id INTEGER PRIMARY KEY, nonce TEXT UNIQUE, group_id INTEGER REFERENCES grp ON DELETE CASCADE, body TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS delivery(id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES job ON DELETE CASCADE, phone TEXT, status TEXT DEFAULT 'pending');
    UPDATE delivery SET status='interrupted (check Twilio logs)' WHERE status='pending';
    """)

keyfile = DATA / "secret.key"
if not keyfile.exists():
    keyfile.write_text(secrets.token_hex(32))
    keyfile.chmod(0o600)

app = Flask(__name__)
app.config.update(SECRET_KEY=keyfile.read_text(), MAX_CONTENT_LENGTH=1_000_000,
    SESSION_COOKIE_SAMESITE="Strict", SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=8 * 3600)
fails = []  # recent failed logins (single worker process)

def q(sql, *args):
    if "db" not in g:
        g.db = connect()
    return g.db.execute(sql, args)

@app.teardown_appcontext
def close(_):
    if "db" in g:
        g.db.close()

def csrf():
    return session.setdefault("csrf", secrets.token_hex(16))
app.jinja_env.globals["csrf"] = csrf

@app.before_request
def guard():
    if request.endpoint == "static":
        return
    if request.method == "POST" and not secrets.compare_digest(request.form.get("csrf", "").encode(), session.get("csrf", "-").encode()):
        abort(400, "Form expired. Go back and reload the page.")
    if request.endpoint != "login" and not session.get("auth"):
        return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    row = q("SELECT hash FROM admin").fetchone()
    if request.method == "POST":
        fails[:] = [t for t in fails if time.time() - t < 900]
        pw = request.form.get("password", "")
        if len(fails) >= 5:
            flash("Too many attempts. Try again in 15 minutes.")
        elif not row:
            if not secrets.compare_digest(request.form.get("token", "").encode(), TOKEN.encode()):
                fails.append(time.time())
                flash("That Twilio auth token doesn't match.")
            elif len(pw) < 10:
                flash("Use at least 10 characters.")
            else:
                q("INSERT INTO admin VALUES(1,?)", generate_password_hash(pw))
                flash("Password created. Log in with it.")
                return redirect(url_for("login"))
        elif check_password_hash(row["hash"], pw):
            session.clear()
            session.permanent = True
            session["auth"] = True
            return redirect(url_for("home"))
        else:
            fails.append(time.time())
            flash("Wrong password.")
    return render_template("login.html", setup=not row)

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

def normalize(raw):
    raw = raw.strip()
    if not re.fullmatch(r"\+?[\d\s().-]+", raw):
        return None
    d = re.sub(r"\D", "", raw)
    if not raw.startswith("+"):
        if CC == "1":
            d = d if len(d) == 11 and d[0] == "1" else "1" + d if len(d) == 10 else ""
        else:
            d = CC + d.lstrip("0")
    return "+" + d if 8 <= len(d) <= 15 else None

def add_numbers(gid):
    values = [v for v in re.split(r"[\n,;]", request.form.get("numbers", "")) if v.strip()]
    f = request.files.get("csv")
    if f and f.filename:
        rows = list(csv.reader(io.StringIO(f.read().decode("utf-8-sig", "replace"))))
        col = next((i for i, h in enumerate(rows[0] if rows else [])
                    if re.search("phone|mobile|cell|number", h, re.I) and not normalize(h)), None)
        if col is None:
            values += [v for r in rows for v in r if v.strip()]
        else:
            values += [r[col] for r in rows[1:] if len(r) > col and r[col].strip()]
    added = bad = 0
    for v in values:
        phone = normalize(v)
        if phone:
            added += q("INSERT OR IGNORE INTO number(group_id,phone) VALUES(?,?)", gid, phone).rowcount
        else:
            bad += 1
    if values:
        flash(f"Added {added}. Skipped {bad} invalid and {len(values)-added-bad} duplicate.")

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        try:
            gid = q("INSERT INTO grp(name) VALUES(?)", name or abort(400)).lastrowid
        except sqlite3.IntegrityError:
            flash("A group with that name already exists.")
        else:
            add_numbers(gid)
            return redirect(url_for("group", gid=gid))
    groups = q("SELECT grp.*, COUNT(number.id) n FROM grp LEFT JOIN number ON group_id=grp.id GROUP BY grp.id ORDER BY name")
    return render_template("home.html", groups=groups.fetchall())

def get_group(gid):
    return q("SELECT * FROM grp WHERE id=?", gid).fetchone() or abort(404)

@app.get("/group/<int:gid>")
def group(gid):
    chosen = q("SELECT * FROM template WHERE id=?", request.args.get("template", 0)).fetchone()
    return render_template("group.html", group=get_group(gid), chosen=chosen,
        message=chosen["body"] if chosen else session.pop("draft", ""),
        templates=q("SELECT * FROM template ORDER BY name").fetchall(),
        numbers=q("SELECT * FROM number WHERE group_id=? ORDER BY phone", gid).fetchall(),
        jobs=q("SELECT * FROM job WHERE group_id=? ORDER BY id DESC LIMIT 5", gid).fetchall())

@app.post("/group/<int:gid>")
def act(gid):
    get_group(gid)
    f = request.form
    action, message = f.get("action"), f.get("message", "").strip()
    if action == "add":
        add_numbers(gid)
    elif action == "remove":
        q("DELETE FROM number WHERE id=? AND group_id=?", f.get("number"), gid)
    elif action == "rename" and f.get("name", "").strip():
        q("UPDATE OR IGNORE grp SET name=? WHERE id=?", f["name"].strip(), gid)
    elif action == "delete" and f.get("sure"):
        q("DELETE FROM grp WHERE id=?", gid)
        return redirect(url_for("home"))
    elif action == "save_template":
        session["draft"] = message
        name = f.get("template_name", "").strip()
        if name and message:
            q("INSERT INTO template(name,body) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET body=excluded.body", name, message)
            flash("Template saved.")
        else:
            flash("A template needs a name and a message.")
    elif action == "delete_template":
        q("DELETE FROM template WHERE id=?", f.get("template_id"))
    elif action == "review":
        count = q("SELECT COUNT(*) FROM number WHERE group_id=?", gid).fetchone()[0]
        if message and len(message) <= 1600 and count:
            single, multi = (160, 153) if message.isascii() else (70, 67)
            parts = 1 if len(message) <= single else -(-len(message) // multi)
            return render_template("confirm.html", group=get_group(gid), message=message,
                count=count, parts=parts, nonce=secrets.token_hex(16))
        session["draft"] = message
        flash("Enter a message (1600 characters max) and add at least one number.")
    elif action == "edit":
        session["draft"] = message
    return redirect(url_for("group", gid=gid))

def deliver(job_id, body):
    db = connect()
    sender = {"MessagingServiceSid": SERVICE} if SERVICE else {"From": FROM}
    with requests.Session() as http:
        for row in db.execute("SELECT * FROM delivery WHERE job_id=?", (job_id,)).fetchall():
            try:
                r = http.post(f"https://api.twilio.com/2010-04-01/Accounts/{SID}/Messages.json",
                    auth=(SID, TOKEN), data={"To": row["phone"], "Body": body, **sender}, timeout=15)
                status = "accepted" if r.ok else "failed: " + r.json().get("message", str(r.status_code))
            except (requests.RequestException, ValueError):
                status = "unknown (check Twilio logs)"
            db.execute("UPDATE delivery SET status=? WHERE id=?", (status, row["id"]))
    db.close()

@app.post("/group/<int:gid>/send")
def send(gid):
    get_group(gid)
    nonce, body = request.form["nonce"], request.form["message"].strip()
    q("BEGIN")
    cur = q("INSERT OR IGNORE INTO job(nonce,group_id,body) VALUES(?,?,?)", nonce, gid, body)
    if cur.rowcount:
        q("INSERT INTO delivery(job_id,phone) SELECT ?,phone FROM number WHERE group_id=?", cur.lastrowid, gid)
    q("COMMIT")
    job_id = q("SELECT id FROM job WHERE nonce=?", nonce).fetchone()[0]
    if cur.rowcount:
        threading.Thread(target=deliver, args=(job_id, body), daemon=True).start()
    return redirect(url_for("job", job_id=job_id))

@app.get("/job/<int:job_id>")
def job(job_id):
    j = q("SELECT * FROM job WHERE id=?", job_id).fetchone() or abort(404)
    rows = q("SELECT * FROM delivery WHERE job_id=?", job_id).fetchall()
    return render_template("job.html", job=j, rows=rows, left=sum(r["status"] == "pending" for r in rows))
