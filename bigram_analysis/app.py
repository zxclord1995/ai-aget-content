#!/usr/bin/env python3
"""
app.py — локальная Flask-обёртка над bigram_analysis.py.

Запуск:  py app.py
Откроется на http://localhost:5000 (или следующий свободный порт).

Без аутентификации, без БД. История = папки на диске:
  ~/bigram_analysis/projects/<topic>_<timestamp>/

Один фоновый воркер: анализы выполняются строго по одному. Причина —
MORPH и _LEMMA_CACHE в bigram_analysis это module-global; параллельные
прогоны дали бы гонку на записи в кэш.
"""
import io
import json
import queue
import re
import shutil
import socket
import threading
import traceback
import uuid
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from bigram_analysis import run_analysis, SUPPORTED_EXTENSIONS

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64 MB на запрос

ROOT = Path.home() / "bigram_analysis" / "projects"
ROOT.mkdir(parents=True, exist_ok=True)

# ---- состояние задач (in-memory, теряется при перезапуске) ----
JOBS = {}
LOCK = threading.Lock()
Q = queue.Queue()


def set_job(job_id, **kw):
    with LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kw)


def get_job(job_id):
    with LOCK:
        j = JOBS.get(job_id)
        return dict(j) if j else None


def worker():
    while True:
        job_id, params = Q.get()
        cb = lambda stage, pct, detail="": set_job(job_id, stage=stage, pct=pct, detail=detail)
        set_job(job_id, status="running")
        try:
            res = run_analysis(progress_callback=cb, **params)
            set_job(job_id, status="done", result=res)
        except Exception as e:
            set_job(job_id, status="error", error=str(e), tb=traceback.format_exc())
        finally:
            Q.task_done()


threading.Thread(target=worker, daemon=True).start()


# ---- helpers ----
def slug(s):
    """Имя темы → безопасный сегмент пути (Cyrillic ок)."""
    s = re.sub(r"[^\w\-]+", "_", s, flags=re.UNICODE).strip("_")
    return s or "analysis"


def safe_name(fn):
    """Имя файла без path-traversal и Windows-запрещённых символов."""
    n = Path(fn).name
    n = re.sub(r'[<>:"/\\|?*]+', "_", n)
    return n or "file.html"


def project_dir(name):
    """Резолв папки проекта с защитой от выхода за ROOT."""
    if "/" in name or "\\" in name or ".." in name:
        abort(404)
    p = (ROOT / name).resolve()
    if not p.is_dir() or ROOT.resolve() not in p.parents:
        abort(404)
    return p


def read_data(d):
    f = d / "data.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {}


def supported(fn):
    return Path(fn).suffix.lower() in SUPPORTED_EXTENSIONS


# ---- routes ----
@app.get("/")
def index():
    dirs = sorted((p for p in ROOT.glob("*") if p.is_dir()),
                  key=lambda p: p.stat().st_mtime, reverse=True)[:10]
    items = []
    for d in dirs:
        data = read_data(d)
        meta = data.get("meta", {})
        methods = [pg.get("method", "") for pg in data.get("pages", [])]
        items.append({
            "project": d.name,
            "topic": meta.get("topic") or d.name.rsplit("_", 1)[0],
            "date": meta.get("date", ""),
            "our": meta.get("our_url_display", ""),
            "has_dashboard": (d / "dashboard.html").exists(),
            "has_xlsx": (d / "analysis.xlsx").exists(),
            "has_dump": (d / "dump").is_dir(),
            "warn": any(m == "bs4_fallback" for m in methods),
        })
    return render_template("index.html", items=items)


@app.get("/new")
def new():
    return render_template("new.html")


@app.post("/api/analyze")
def analyze():
    topic = (request.form.get("topic") or "").strip()
    if not topic:
        return jsonify(error="Не указана тема"), 400

    our = request.files.get("our")
    comps = [f for f in request.files.getlist("competitor") if f and f.filename]
    if not our or not our.filename:
        return jsonify(error="Не загружена наша страница"), 400
    if not comps:
        return jsonify(error="Не загружены конкуренты"), 400
    if not supported(our.filename):
        return jsonify(error=f"Наша страница: неподдерживаемый формат «{Path(our.filename).suffix}»"), 400
    bad = [f.filename for f in comps if not supported(f.filename)]
    if bad:
        return jsonify(error="Неподдерживаемый формат: " + ", ".join(bad)), 400

    proj = ROOT / f"{slug(topic)}_{datetime.now():%Y%m%d-%H%M%S}"
    our_dir = proj / "our"
    comp_dir = proj / "competitors"
    our_dir.mkdir(parents=True)
    comp_dir.mkdir()
    our.save(str(our_dir / safe_name(our.filename)))
    for f in comps:
        f.save(str(comp_dir / safe_name(f.filename)))

    job_id = uuid.uuid4().hex[:12]
    with LOCK:
        JOBS[job_id] = {"status": "queued", "stage": "queued", "pct": 0,
                        "detail": "", "project": proj.name, "topic": topic}
    Q.put((job_id, dict(
        our_files=sorted(str(p) for p in our_dir.glob("*")),
        comp_files=sorted(str(p) for p in comp_dir.glob("*")),
        output_dir=str(proj),
        topic=topic,
        min_freq=int(request.form.get("min_freq") or 2),
        top_n=int(request.form.get("top_n") or 300),
        dump_text=True,  # в Flask дампим всегда — локальный дебаг, текст под рукой
    )))
    return jsonify(job_id=job_id, project=proj.name)


@app.get("/api/progress/<job_id>")
def progress(job_id):
    j = get_job(job_id)
    if not j:
        abort(404)
    return jsonify(j)


@app.get("/p/<project>/dashboard")
def dash(project):
    f = project_dir(project) / "dashboard.html"
    if not f.exists():
        abort(404)
    return send_file(f)


@app.get("/p/<project>/xlsx")
def xlsx(project):
    f = project_dir(project) / "analysis.xlsx"
    if not f.exists():
        abort(404)
    return send_file(f, as_attachment=True, download_name=f"{project}.xlsx")


@app.get("/p/<project>/dump.zip")
def dumpzip(project):
    d = project_dir(project) / "dump"
    if not d.is_dir():
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(d.glob("*")):
            if f.is_file():
                z.write(f, f.name)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip",
                     as_attachment=True, download_name=f"{project}_dump.zip")


@app.post("/api/p/<project>/delete")
def delete(project):
    shutil.rmtree(project_dir(project))
    return jsonify(ok=True)


@app.get("/p/<project>/<path:filename>")
def project_file(project, filename):
    # dashboard.html ссылается на относительный analysis.xlsx (в file://-режиме он лежит
    # рядом); под Flask отдаём файлы проекта по реальному имени. Явные роуты выше
    # специфичнее этого правила и матчатся раньше — сюда попадает только остаток.
    base = project_dir(project)
    target = (base / filename).resolve()
    if base.resolve() not in target.parents or not target.is_file():
        abort(404)
    return send_file(target)


def free_port(start=5000, tries=30):
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:  # !=0 → порт свободен
                return p
    return start


if __name__ == "__main__":
    port = free_port()
    url = f"http://localhost:{port}"
    print(f" * bigram_analysis UI → {url}")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(port=port, debug=False, threaded=True)
