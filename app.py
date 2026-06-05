import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from uuid import uuid4

from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv():
        env_path = BASE_DIR / ".env"
        if not env_path.exists():
            return None
        for raw_line in env_path.read_text().splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
        return None

try:
    from markdown import markdown
except ImportError:
    def markdown(value, extensions=None):
        escaped = (
            (value or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
        paragraphs = [f"<p>{line}</p>" for line in escaped.splitlines() if line.strip()]
        return "\n".join(paragraphs)


BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = INSTANCE_DIR / "currentaffairs.sqlite"
TOKEN_LIMIT = 40
SESSION_HOURS = 12
DAILY_FEED_SIZE = 5

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-currentaffairs-secret")
app.config["UPLOAD_FOLDER"] = str(UPLOAD_DIR)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    INSTANCE_DIR.mkdir(exist_ok=True)
    UPLOAD_DIR.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            created_at TEXT NOT NULL,
            admin INTEGER NOT NULL DEFAULT 0,
            is_deleted INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            heading TEXT NOT NULL,
            article TEXT NOT NULL,
            ndate TEXT NOT NULL,
            category TEXT NOT NULL,
            relevancy TEXT NOT NULL,
            source TEXT,
            created_by INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (created_by) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS tokens (
            user_id INTEGER NOT NULL,
            ndate TEXT NOT NULL,
            num_runs INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, ndate),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS pinned_results (
            user_id INTEGER NOT NULL,
            result_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, result_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (result_id) REFERENCES results(id)
        );
        """
    )
    admin_email = os.getenv("ADMIN_EMAIL", "admin@currentaffairs.ai").lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "admin123")
    existing = db.execute("SELECT id FROM users WHERE email = ?", (admin_email,)).fetchone()
    if existing is None:
        db.execute(
            "INSERT INTO users (email, password, created_at, admin) VALUES (?, ?, ?, 1)",
            (admin_email, generate_password_hash(admin_password), datetime.utcnow().isoformat()),
        )
    if db.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0:
        seed_articles(db)
    db.commit()
    db.close()


def seed_articles(db):
    samples = [
        (
            "Union Budget 2025 Focuses on Fiscal Discipline and Infrastructure",
            "The Union Budget highlights capital expenditure, targeted welfare delivery, and tax reforms. For exam preparation, focus on fiscal deficit targets, infrastructure corridors, MSME credit, and green growth allocations.",
            "Economy",
            "High",
        ),
        (
            "India Expands Semiconductor Manufacturing Incentives",
            "New incentives aim to attract chip fabrication, packaging, and design investments. The policy connects to strategic autonomy, electronics exports, and supply-chain resilience.",
            "Science & Technology",
            "High",
        ),
        (
            "Supreme Court Strengthens Data Privacy Safeguards",
            "The court emphasized proportionality, consent, and oversight in digital governance. Aspirants should link the issue with fundamental rights, data protection law, and state accountability.",
            "Polity",
            "High",
        ),
        (
            "RBI Keeps Repo Rate Stable Amid Inflation Watch",
            "The monetary policy committee retained a cautious stance while monitoring food inflation and growth momentum. Revise repo rate, inflation targeting, and transmission to lending rates.",
            "Economy",
            "Medium",
        ),
        (
            "India Launches Climate-Resilient Agriculture Mission",
            "The mission promotes drought-resistant seeds, water efficiency, and advisory systems for farmers. It is relevant for environment, agriculture, and disaster-management themes.",
            "Environment",
            "High",
        ),
        (
            "New Education Guidelines Encourage AI Literacy",
            "Schools and universities are encouraged to add AI literacy, ethics, and digital skills modules. The topic connects education policy with workforce readiness.",
            "Education",
            "Medium",
        ),
    ]
    today = date.today().isoformat()
    for heading, article, category, relevancy in samples:
        db.execute(
            """
            INSERT INTO results (heading, article, ndate, category, relevancy, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (heading, article, today, category, relevancy, "Seed data", datetime.utcnow().isoformat()),
        )


def current_user():
    token = session.get("session_id")
    if not token:
        return None
    row = get_db().execute(
        """
        SELECT users.*, sessions.expires_at
        FROM sessions JOIN users ON users.id = sessions.user_id
        WHERE sessions.id = ? AND users.is_deleted = 0
        """,
        (token,),
    ).fetchone()
    if row is None:
        session.clear()
        return None
    if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
        get_db().execute("DELETE FROM sessions WHERE id = ?", (token,))
        get_db().commit()
        session.clear()
        flash("Your session expired. Please log in again.", "warning")
        return None
    return row


@app.before_request
def load_user():
    g.user = current_user()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        if not g.user["admin"]:
            flash("Admin access is required.", "error")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)

    return wrapped


def token_state(user_id):
    today = date.today().isoformat()
    row = get_db().execute(
        "SELECT num_runs FROM tokens WHERE user_id = ? AND ndate = ?", (user_id, today)
    ).fetchone()
    used = row["num_runs"] if row else 0
    return used, max(TOKEN_LIMIT - used, 0)


def consume_token(user_id):
    used, remaining = token_state(user_id)
    if remaining <= 0:
        return False
    today = date.today().isoformat()
    get_db().execute(
        """
        INSERT INTO tokens (user_id, ndate, num_runs) VALUES (?, ?, 1)
        ON CONFLICT(user_id, ndate) DO UPDATE SET num_runs = num_runs + 1
        """,
        (user_id, today),
    )
    get_db().commit()
    return True


def render_markdown(value):
    return markdown(value or "", extensions=["extra", "sane_lists"])


app.jinja_env.filters["md"] = render_markdown


def classify_category(text):
    rules = {
        "Economy": ["budget", "rbi", "inflation", "tax", "gdp", "bank", "fiscal"],
        "Polity": ["court", "constitution", "parliament", "bill", "rights", "governance"],
        "Environment": ["climate", "forest", "pollution", "biodiversity", "agriculture"],
        "Science & Technology": ["ai", "space", "semiconductor", "technology", "digital", "cyber"],
        "International Relations": ["treaty", "global", "united nations", "foreign", "summit"],
        "Education": ["education", "school", "university", "exam", "student"],
    }
    lowered = text.lower()
    scores = {category: sum(term in lowered for term in terms) for category, terms in rules.items()}
    category, score = max(scores.items(), key=lambda item: item[1])
    return category if score else "General Studies"


def relevance_for(text):
    lowered = text.lower()
    high_terms = ["upsc", "policy", "constitution", "budget", "climate", "rbi", "security", "mission"]
    medium_terms = ["scheme", "education", "technology", "state", "report", "index"]
    if any(term in lowered for term in high_terms):
        return "High"
    if any(term in lowered for term in medium_terms):
        return "Medium"
    return "Low"


def summarize_offline(query, source_text=""):
    text = " ".join((source_text or query).split())
    category = classify_category(text)
    relevancy = relevance_for(text)
    topic = query.strip()
    heading = f"Exam Brief: {topic.title()}"
    if len(heading) > 90:
        heading = heading[:87] + "..."
    article = (
        f"**Context:** {topic} is relevant for current-affairs preparation because it can connect "
        f"with policy, institutions, recent government decisions, and analytical mains questions.\n\n"
        f"**Key points for revision:**\n"
        f"- Identify the ministry, regulator, court, or international body connected with the issue.\n"
        f"- Note the policy objective, important data points, schemes, and constitutional or economic links.\n"
        f"- Prepare one balanced mains point covering benefits, challenges, and the way forward.\n\n"
        f"**Exam lens:** Category: {category}. Relevance: {relevancy}. Use this topic for prelims facts "
        f"and mains answer examples."
    )
    return heading, article, category, relevancy


def yesterday_date():
    return (date.today() - timedelta(days=1)).isoformat()


def offline_daily_feed(target_date):
    topics = [
        ("Government policy and governance updates", "Polity", "High"),
        ("Economy, banking, inflation, and budget-linked developments", "Economy", "High"),
        ("Environment, climate, agriculture, and disaster-management issues", "Environment", "High"),
        ("Science, technology, space, AI, and cybersecurity developments", "Science & Technology", "Medium"),
        ("International relations, treaties, summits, and global reports", "International Relations", "Medium"),
    ]
    feed = []
    for topic, category, relevancy in topics[:DAILY_FEED_SIZE]:
        heading = f"Daily Current Affairs: {topic}"
        article = (
            f"**Context:** This placeholder brief is prepared for {target_date}. Add a live Gemini response "
            f"or update it from the admin panel with verified news from yesterday.\n\n"
            f"**Key points for revision:**\n"
            f"- Track the institution, ministry, regulator, or international body involved.\n"
            f"- Note the policy objective, important terms, and possible prelims facts.\n"
            f"- Prepare a mains-ready point on significance, challenges, and way forward.\n\n"
            f"**Exam lens:** This topic is useful for {category.lower()} questions and daily revision."
        )
        feed.append((heading, article, category, relevancy))
    return feed


def parse_daily_feed(text, target_date):
    items = []
    blocks = re.split(r"\n\s*---+\s*\n", text.strip())
    if len(blocks) == 1:
        blocks = re.split(r"\n\s*(?=Heading\s*:)", text.strip(), flags=re.I)
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        heading, article, category, relevancy = parse_ai_summary(block, f"current affairs for {target_date}")
        if article and len(article) > 40:
            items.append((heading, article, category, relevancy))
    return items[:DAILY_FEED_SIZE]


def generate_daily_feed(target_date):
    api_key = os.getenv("GEMINI_API_KEY")
    if api_key:
        try:
            prompt = (
                "Create 5 exam-focused current-affairs briefs for Indian competitive exam aspirants "
                f"covering important news from {target_date}. Prefer India-relevant national, economy, "
                "polity, environment, science/technology, and international topics. If exact live news is "
                "not available, create cautious topic briefs and do not invent precise numbers.\n\n"
                "For each item use exactly this format, separated by a line containing only ---:\n"
                "Heading: <short news-style heading>\n"
                "Summary: <90-140 words with context, key facts, and exam relevance>\n"
                "Category: <Economy/Polity/Environment/Science & Technology/International Relations/Education/General Studies>\n"
                "Relevancy: <High/Medium/Low>"
            )
            text, model_name = generate_with_gemini(prompt)
            parsed = parse_daily_feed(text, target_date)
            if parsed:
                return parsed, f"Gemini daily feed ({model_name})"
        except Exception as exc:
            app.logger.warning("Gemini daily feed failed, using offline fallback: %s", exc)
    return offline_daily_feed(target_date), "Offline daily feed"


def gemini_model_candidates():
    configured = os.getenv("GEMINI_MODEL", "").strip()
    candidates = [
        configured,
        "gemini-2.0-flash",
        "gemini-2.5-flash",
        "gemini-1.5-flash",
    ]
    return [name for index, name in enumerate(candidates) if name and name not in candidates[:index]]


def generate_with_gemini(prompt):
    import google.generativeai as genai

    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    last_error = None
    for model_name in gemini_model_candidates():
        try:
            model = genai.GenerativeModel(model_name)
            response = model.generate_content(
                prompt,
                request_options={"timeout": int(os.getenv("GEMINI_TIMEOUT_SECONDS", "12"))},
            )
            return response.text.strip(), model_name
        except Exception as exc:
            last_error = exc
            app.logger.warning("Gemini model %s failed: %s", model_name, exc)
    raise RuntimeError(f"No configured Gemini model worked: {last_error}")


def ensure_yesterday_feed():
    target_date = yesterday_date()
    db = get_db()
    count = db.execute(
        "SELECT COUNT(*) FROM results WHERE ndate = ? AND (source LIKE ? OR source = ?)",
        (target_date, "Gemini daily feed%", "Offline daily feed"),
    ).fetchone()[0]
    if count > 0:
        return target_date, False
    feed, source = generate_daily_feed(target_date)
    for heading, article, category, relevancy in feed:
        db.execute(
            """
            INSERT INTO results (heading, article, ndate, category, relevancy, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (heading, article, target_date, category, relevancy, source, datetime.utcnow().isoformat()),
        )
    db.commit()
    return target_date, True


def parse_ai_summary(text, query):
    heading = re.search(r"^\s*Heading\s*:\s*(.+)$", text, re.I | re.M)
    summary = re.search(
        r"^\s*Summary\s*:\s*(.+?)(?=^\s*Category\s*:|^\s*Relevancy\s*:|\Z)",
        text,
        re.I | re.M | re.S,
    )
    category = re.search(r"^\s*Category\s*:\s*(.+)$", text, re.I | re.M)
    relevancy = re.search(r"^\s*Relevancy\s*:\s*(High|Medium|Low)\s*$", text, re.I | re.M)
    clean_text = text.strip()
    clean_heading = heading.group(1).strip() if heading else f"AI Brief: {query.title()}"
    clean_summary = summary.group(1).strip() if summary else clean_text
    clean_summary = re.sub(r"^\s*(Heading|Category|Relevancy)\s*:.*$", "", clean_summary, flags=re.I | re.M).strip()
    return (
        clean_heading[:120],
        clean_summary,
        category.group(1).strip()[:60] if category else classify_category(clean_text + " " + query),
        relevancy.group(1).title() if relevancy else relevance_for(clean_text + " " + query),
    )


def search_existing_articles(query):
    like = f"%{query}%"
    return get_db().execute(
        """
        SELECT r.*,
               CASE WHEN p.result_id IS NULL THEN 0 ELSE 1 END AS pinned
        FROM results r
        LEFT JOIN pinned_results p ON p.result_id = r.id AND p.user_id = ?
        WHERE r.heading LIKE ? OR r.article LIKE ? OR r.category LIKE ?
        ORDER BY
            CASE r.relevancy WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
            r.ndate DESC,
            r.id DESC
        LIMIT 5
        """,
        (g.user["id"], like, like, like),
    ).fetchall()


def create_ai_summary(query):
    api_key = os.getenv("GEMINI_API_KEY")
    if api_key:
        try:
            prompt = (
                "You are CurrentAffairs.AI for UPSC/MPSC/banking exam aspirants.\n"
                "Do not repeat the user query as the answer. Create a useful current-affairs brief.\n"
                "Return exactly this format:\n"
                "Heading: <short news-style heading>\n"
                "Summary: <120-180 words with context, key facts, and exam relevance>\n"
                "Category: <Economy/Polity/Environment/Science & Technology/International Relations/Education/General Studies>\n"
                "Relevancy: <High/Medium/Low>\n\n"
                f"User query: {query}"
            )
            text, _model_name = generate_with_gemini(prompt)
            return parse_ai_summary(text, query)
        except Exception as exc:
            app.logger.warning("Gemini summary failed, using offline fallback: %s", exc)
    return summarize_offline(query)


@app.route("/")
def home():
    if g.user:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        if not email or "@" not in email:
            flash("Enter a valid email address.", "error")
        elif len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        else:
            try:
                get_db().execute(
                    "INSERT INTO users (email, password, created_at) VALUES (?, ?, ?)",
                    (email, generate_password_hash(password), datetime.utcnow().isoformat()),
                )
                get_db().commit()
                flash("Account created. Log in to start revising.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email is already registered.", "error")
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM users WHERE email = ? AND is_deleted = 0", (email,)
        ).fetchone()
        if user and check_password_hash(user["password"], password):
            session_id = uuid4().hex
            expires = datetime.utcnow() + timedelta(hours=SESSION_HOURS)
            get_db().execute(
                "INSERT INTO sessions (id, user_id, expires_at) VALUES (?, ?, ?)",
                (session_id, user["id"], expires.isoformat()),
            )
            get_db().commit()
            session.clear()
            session["session_id"] = session_id
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    if session.get("session_id"):
        get_db().execute("DELETE FROM sessions WHERE id = ?", (session["session_id"],))
        get_db().commit()
    session.clear()
    flash("Logged out successfully.", "success")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    default_date, generated_yesterday = ensure_yesterday_feed()
    selected_date = request.args.get("date") or default_date
    category = request.args.get("category") or ""
    relevancy = request.args.get("relevancy") or ""
    query = request.args.get("q", "").strip()
    sql = [
        "SELECT r.*, CASE WHEN p.result_id IS NULL THEN 0 ELSE 1 END AS pinned",
        "FROM results r",
        "LEFT JOIN pinned_results p ON p.result_id = r.id AND p.user_id = ?",
        "WHERE 1 = 1",
    ]
    params = [g.user["id"]]
    if selected_date:
        sql.append("AND r.ndate = ?")
        params.append(selected_date)
    if category:
        sql.append("AND r.category = ?")
        params.append(category)
    if relevancy:
        sql.append("AND r.relevancy = ?")
        params.append(relevancy)
    if query:
        sql.append("AND (r.heading LIKE ? OR r.article LIKE ? OR r.category LIKE ?)")
        params.extend([f"%{query}%", f"%{query}%", f"%{query}%"])
    sql.append("ORDER BY r.ndate DESC, r.id DESC")
    articles = get_db().execute(" ".join(sql), params).fetchall()
    categories = get_db().execute("SELECT DISTINCT category FROM results ORDER BY category").fetchall()
    used, remaining = token_state(g.user["id"])
    return render_template(
        "dashboard.html",
        articles=articles,
        categories=categories,
        used=used,
        remaining=remaining,
        filters={"date": selected_date, "category": category, "relevancy": relevancy, "q": query},
        default_date=default_date,
        generated_yesterday=generated_yesterday,
    )


@app.route("/search", methods=["GET", "POST"])
@login_required
def search():
    ai_result = None
    related_results = []
    query = ""
    if request.method == "POST":
        query = request.form.get("query", "").strip()
        if not query:
            flash("Enter a topic or natural-language question.", "error")
        elif not consume_token(g.user["id"]):
            flash("Daily AI search limit exceeded. Try again tomorrow.", "error")
        else:
            related_results = search_existing_articles(query)
            heading, article, category, relevancy = create_ai_summary(query)
            cursor = get_db().execute(
                """
                INSERT INTO results (heading, article, ndate, category, relevancy, source, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    heading,
                    article,
                    date.today().isoformat(),
                    category,
                    relevancy,
                    "Gemini AI" if os.getenv("GEMINI_API_KEY") else "Offline AI fallback",
                    g.user["id"],
                    datetime.utcnow().isoformat(),
                ),
            )
            get_db().commit()
            ai_result = get_db().execute(
                """
                SELECT r.*, 0 AS pinned FROM results r WHERE r.id = ?
                """,
                (cursor.lastrowid,),
            ).fetchone()
    used, remaining = token_state(g.user["id"])
    return render_template(
        "search.html",
        query=query,
        ai_result=ai_result,
        related_results=related_results,
        used=used,
        remaining=remaining,
    )


@app.route("/pin/<int:result_id>", methods=["POST"])
@login_required
def pin(result_id):
    get_db().execute(
        """
        INSERT OR IGNORE INTO pinned_results (user_id, result_id, created_at)
        VALUES (?, ?, ?)
        """,
        (g.user["id"], result_id, datetime.utcnow().isoformat()),
    )
    get_db().commit()
    flash("Article pinned for revision.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/unpin/<int:result_id>", methods=["POST"])
@login_required
def unpin(result_id):
    get_db().execute(
        "DELETE FROM pinned_results WHERE user_id = ? AND result_id = ?", (g.user["id"], result_id)
    )
    get_db().commit()
    flash("Article removed from pinned revision.", "success")
    return redirect(request.referrer or url_for("pinned"))


@app.route("/pinned")
@login_required
def pinned():
    articles = get_db().execute(
        """
        SELECT r.*, 1 AS pinned
        FROM pinned_results p JOIN results r ON r.id = p.result_id
        WHERE p.user_id = ?
        ORDER BY p.created_at DESC
        """,
        (g.user["id"],),
    ).fetchall()
    return render_template("pinned.html", articles=articles)


@app.route("/admin", methods=["GET", "POST"])
@admin_required
def admin():
    if request.method == "POST":
        heading = request.form.get("heading", "").strip()
        article = request.form.get("article", "").strip()
        category = request.form.get("category", "").strip()
        relevancy = request.form.get("relevancy", "Medium")
        ndate = request.form.get("ndate") or date.today().isoformat()
        uploaded = request.files.get("image")
        source = "Admin entry"
        if uploaded and uploaded.filename:
            filename = secure_filename(uploaded.filename)
            target = UPLOAD_DIR / f"{uuid4().hex}_{filename}"
            uploaded.save(target)
            source = filename
        if not article:
            article = "Image uploaded for summarization. Add extracted text or configure an OCR/Groq workflow."
        if not heading:
            heading, article, inferred_category, inferred_relevancy = summarize_offline(
                article[:80] or "Uploaded news article", article
            )
            category = category or inferred_category
            relevancy = relevancy or inferred_relevancy
        category = category or classify_category(article)
        get_db().execute(
            """
            INSERT INTO results (heading, article, ndate, category, relevancy, source, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                heading,
                article,
                ndate,
                category,
                relevancy,
                source,
                g.user["id"],
                datetime.utcnow().isoformat(),
            ),
        )
        get_db().commit()
        flash("News summary published.", "success")
        return redirect(url_for("admin"))
    articles = get_db().execute("SELECT * FROM results ORDER BY id DESC LIMIT 20").fetchall()
    return render_template("admin.html", articles=articles, today=date.today().isoformat())


@app.route("/admin/delete/<int:result_id>", methods=["POST"])
@admin_required
def delete_article(result_id):
    get_db().execute("DELETE FROM pinned_results WHERE result_id = ?", (result_id,))
    get_db().execute("DELETE FROM results WHERE id = ?", (result_id,))
    get_db().commit()
    flash("Article deleted.", "success")
    return redirect(url_for("admin"))


if __name__ == "__main__":
    init_db()
    app.run(debug=True)
