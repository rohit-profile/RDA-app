import datetime as dt, io, re, shutil, tempfile, threading, time, uuid, webbrowser, zipfile
from pathlib import Path
import pymupdf
from flask import Flask, abort, jsonify, render_template, request, send_file
import engine

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
ROOT = Path(tempfile.gettempdir()) / "rda_maker"
ROOT.mkdir(exist_ok=True)
for old in ROOT.iterdir():
    if time.time() - old.stat().st_mtime > 86400:
        shutil.rmtree(old, ignore_errors=True)

def job_dir(job):
    if not re.fullmatch(r"[0-9a-f]{32}", job or "") or not (ROOT / job).is_dir():
        raise ValueError("Your session has expired. Please upload your files again.")
    return ROOT / job

@app.errorhandler(ValueError)
def bad(e):
    return jsonify(error=str(e)), 400

@app.errorhandler(413)
def too_big(e):
    return jsonify(error="The upload is larger than 200 MB."), 413

@app.errorhandler(500)
def crash(e):
    return jsonify(error="Something went wrong. Check the black window for details."), 500

@app.get("/")
def home():
    return render_template("index.html", today=dt.date.today().isoformat())

@app.post("/analyze")
def analyze():
    f = request.files.get("pdf")
    if not f or not f.filename.lower().endswith(".pdf"):
        raise ValueError("Please choose a PDF file.")
    job = uuid.uuid4().hex
    d = ROOT / job
    d.mkdir()
    f.save(d / "in.pdf")
    info = engine.read_pdf(d / "in.pdf", d)
    return jsonify(job=job, **info)

@app.get("/file/<job>/<name>")
def file(job, name):
    if not re.fullmatch(r"(before|after)_\d{3}\.(png|jpg)|preview_\d+\.png", name):
        abort(404)
    return send_file(job_dir(job) / name, max_age=0)

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

def natural(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]

def incoming_images():
    """Images and ZIP contents from the request, each batch in file-name order."""
    out, size = [], 0
    for f in sorted(request.files.getlist("files"), key=lambda f: natural(f.filename or "")):
        if (f.filename or "").lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(f.stream) as z:
                    members = [m for m in z.infolist() if m.filename.lower().endswith(IMAGE_EXT)
                               and "__MACOSX" not in m.filename and not m.filename.split("/")[-1].startswith(".")]
                    for m in sorted(members, key=lambda m: natural(m.filename)):
                        size += m.file_size
                        if size > 400 * 1024 * 1024 or len(out) >= 300:
                            raise ValueError("ZIP is too large (limit: 300 images, 400 MB).")
                        out.append(io.BytesIO(z.read(m)))
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
                raise ValueError("Cannot open this ZIP. Use a normal ZIP without a password.")
        else:
            out.append(f.stream)
    if not out:
        raise ValueError("No images found. Use JPG, PNG or WEBP files, or a ZIP of them.")
    return out

def save_all(pairs):
    saved, skipped = [], 0
    for stream, path in pairs:
        try:
            engine.save_upload_image(stream, path)
            saved.append(path.name)
        except ValueError:
            skipped += 1
    return saved, skipped

@app.post("/before")
def before():
    job = request.form.get("job")
    d = job_dir(job) if job else ROOT / (job := uuid.uuid4().hex)
    d.mkdir(exist_ok=True)
    streams = incoming_images()
    used = [int(p.stem.split("_")[1]) for p in d.glob("before_*.png")]
    start = max(used, default=-1) + 1
    if start + len(streams) > 300:
        raise ValueError("Limit is 300 before photos.")
    saved, skipped = [], 0
    for stream in streams:
        ok, bad_count = save_all([(stream, d / f"before_{start + len(saved):03d}.png")])
        saved += ok
        skipped += bad_count
    if not saved:
        raise ValueError("None of these files could be opened as images.")
    return jsonify(job=job, images=saved, skipped=skipped)

@app.post("/after/<job>")
def after(job):
    d = job_dir(job)
    ids = [int(x) for x in request.form.get("ids", "").split(",") if x.isdigit()]
    if not ids:
        raise ValueError("Add or tick a before photo first.")
    streams = incoming_images()
    saved, skipped, extra = [], 0, max(0, len(streams) - len(ids))
    queue = list(ids)
    for stream in streams:
        if not queue:
            break
        ok, bad_count = save_all([(stream, d / f"after_{queue[0]:03d}.jpg")])
        if ok:
            saved.append([queue.pop(0), ok[0]])
        skipped += bad_count
    if not saved:
        raise ValueError("None of these files could be opened as images.")
    return jsonify(saved=saved, skipped=skipped, extra=extra)

@app.delete("/after/<job>/<int:i>")
def remove_after(job, i):
    (job_dir(job) / f"after_{i:03d}.jpg").unlink(missing_ok=True)
    return jsonify(ok=True)

def options(data, d):
    def num(key, lo, hi, default):
        try:
            v = float(data.get(key, default))
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number.")
        if not lo <= v <= hi:
            raise ValueError(f"{key} must be between {lo} and {hi}.")
        return v
    sizes = {"wide": (13.333, 7.5), "standard": (10, 7.5), "a4": (11.69, 8.27)}
    w, h = sizes.get(data.get("size"), (None, None))
    if w is None:
        w, h = num("width", 6, 40, 13.333), num("height", 4, 30, 7.5)
        if not 1.2 <= w / h <= 2.5:
            raise ValueError("Use a landscape size: width must be 1.2 to 2.5 times the height.")
    closure = str(data.get("closure_date", ""))
    try:
        closure = engine.fmt_date(dt.date.fromisoformat(closure)) if closure else engine.fmt_date(dt.date.today())
    except ValueError:
        raise ValueError("Closure date is not valid.")
    images = []
    for i in data.get("selected", []):
        if type(i) is int and (d / f"before_{i:03d}.png").is_file():
            a = d / f"after_{i:03d}.jpg"
            images.append((d / f"before_{i:03d}.png", a if a.is_file() else None))
    if not images:
        raise ValueError("Tick at least one photo.")
    fit = data.get("fit") if data.get("fit") in ("stretch", "fit", "crop") else "stretch"
    text = lambda k: re.sub(r"[\x00-\x1f]", " ", str(data.get(k, "")))[:120].strip()
    return dict(w=w, h=h, per=int(num("per", 1, 6, 2)), pages=int(num("pages", 0, 100, 0)),
                images=images, fit=fit, header=text("header"), cover=text("cover"), city=text("city"),
                audit_date=text("audit_date"), closure_date=closure, show_cover=bool(data.get("show_cover", True)),
                logo=Path(app.root_path) / "static" / "logo.png")

@app.post("/make/<job>/<kind>")
def make(job, kind):
    d = job_dir(job)
    o = options(request.get_json(silent=True) or {}, d)
    stem = re.sub(r"[^A-Za-z0-9]+", "_", o["header"]).strip("_") or "RDA"
    out = d / f"{uuid.uuid4().hex}.{'pptx' if kind == 'pptx' else 'pdf'}"
    if kind == "pptx":
        engine.write_pptx(o, out)
    elif kind in ("pdf", "preview"):
        engine.write_pdf(o, out)
    else:
        abort(404)
    if kind == "preview":
        for old in d.glob("preview_*.png"):
            old.unlink()
        with pymupdf.open(out) as doc:
            for n, page in enumerate(doc):
                z = 700 / page.rect.width
                page.get_pixmap(matrix=pymupdf.Matrix(z, z)).save(d / f"preview_{n}.png")
            count = len(doc)
        return jsonify(pages=[f"/file/{job}/preview_{n}.png?t={time.time()}" for n in range(count)])
    return send_file(out, as_attachment=True, download_name=f"{stem}_RDA_Closure.{kind}")

if __name__ == "__main__":
    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host="127.0.0.1", port=5000, debug=False)
