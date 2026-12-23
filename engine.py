"""PDF reading, slide layout, PPTX and PDF writing."""
import datetime as dt, io, re
import pymupdf
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls
from pptx.util import Inches, Pt

PROMPT = "Add after photo here"

def fmt_date(d):
    return f"{d.day} {d:%B %Y}"

def parse_store(raw):
    m = re.match(r"\s*(DPI\s*\d+)\s*(.*)", raw, re.I)
    code, rest = (m.group(1).replace(" ", ""), m.group(2)) if m else ("", raw)
    parts = [p.strip() for p in rest.split("-") if p.strip()]
    words = parts[0].title().split() if parts else []
    area = " ".join(words[:-1]) + ", " + words[-1] if len(words) > 1 else " ".join(words)
    city = parts[1].split()[0].title() if len(parts) > 1 else ""
    header = f"{code} {area.upper()}".strip()
    cover = "Domino’s — " + ", ".join(x for x in (code, area) if x)
    return header, cover, city

def read_pdf(path, out_dir):
    try:
        doc = pymupdf.open(path)
        assert doc.is_pdf and not doc.needs_pass and len(doc)
    except Exception:
        raise ValueError("Cannot open this PDF. Use a valid PDF without a password.")
    text = "\n".join(p.get_text() for p in doc)
    store = re.search(r"Store Name\s*\n\s*(.+)", text)
    date = re.search(r"\bDate\s*\n\s*([A-Za-z]+ \d{1,2}, \d{4})", text)
    audit = ""
    if date:
        try:
            audit = fmt_date(dt.datetime.strptime(date.group(1), "%B %d, %Y"))
        except ValueError:
            audit = date.group(1)
    images = []
    for page in doc:
        end = page.search_for("Auditor Name")   # signatures and selfie follow this label
        limit = end[0].y0 - 10 if end else page.rect.height + 1
        found = []
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"]) & page.rect
            if r.width < 60 or r.height < 60 or r.y0 >= limit:
                continue
            found.append((r, info["width"]))
        rows = []
        for r, w in sorted(found, key=lambda f: (f[0].y0 + f[0].y1) / 2):
            cy = (r.y0 + r.y1) / 2
            if rows and abs(cy - rows[-1][0]) < 50:
                rows[-1][1].append((r, w))
            else:
                rows.append((cy, [(r, w)]))
        for _, row in rows:
            for r, w in sorted(row, key=lambda f: f[0].x0):
                zoom = min(max(w / r.width, 2), 6)
                name = f"before_{len(images):03d}.png"
                page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=r).save(out_dir / name)
                images.append(name)
        if end:
            break
    if not images:
        raise ValueError("No audit photos were found in this PDF.")
    header, cover, city = parse_store(store.group(1) if store else "")
    return dict(images=images, header=header, cover=cover, city=city, audit_date=audit)

def save_upload_image(stream, dest):
    try:
        im = ImageOps.exif_transpose(Image.open(stream)).convert("RGB")
    except Exception:
        raise ValueError("Cannot open this image. Use JPG, PNG or WEBP (not HEIC).")
    im.thumbnail((2000, 2000))
    im.save(dest, quality=90)

def slot_boxes(W, H, k):
    """Boxes (inches) for k before and k after photos."""
    cols = 1 if k <= 3 else 2
    rows = -(-k // cols)
    top, gap, side = H * .19, min(W, H) * .018, W * .025
    half = W / 2 - side * 1.6
    bw, bh = (half - gap * (cols - 1)) / cols, (H - top - H * .025 - gap * (rows - 1)) / rows
    def boxes(x0):
        return [(x0 + (i % cols) * (bw + gap), top + (i // cols) * (bh + gap), bw, bh) for i in range(k)]
    return boxes(side), boxes(W / 2 + side * .6)

def build_model(o):
    """One description of all slides, used by both PPTX and PDF writers."""
    W, H, k = o["w"], o["h"], o["per"]
    s = min(W / 13.333, H / 7.5)
    left, right = slot_boxes(W, H, k)
    R = lambda x, y, w, h, c: ("rect", x, y, w, h, c)
    T = lambda t, x, y, w, h, size, c="FFFFFF", b=False, a="l": ("text", t, x, y, w, h, size * s, c, b, a)
    slides = []
    if o["show_cover"]:
        ops = [R(0, 0, W, H, "182B45"), R(W * .735, 0, W * .265, H, "00848A")]
        dates = "  |  ".join(x for x in (o["audit_date"] and f"Audit date: {o['audit_date']}",
                                          o["closure_date"] and f"Closure date: {o['closure_date']}") if x)
        for text, y, h, size, color, bold in (
                ("RDA AUDIT CLOSURE\nPRESENTATION", .17, .2, 34, "FFFFFF", True),
                (o["cover"] + "\n" + o["city"], .40, .19, 22, "DCE6F0", True),
                (dates, .60, .12, 16, "FFFFFF", False),
                ("Before & after photo evidence • Corrective actions • Closure status", .88, .07, 12, "C5D0DD", False)):
            ops.append(T(text, W * .06, H * y, W * .64, H * h, size, color, bold))
        slides.append(dict(ops=ops, content=False))
    imgs = o["images"]
    needed = -(-len(imgs) // k)
    total = o["pages"] or needed
    for n in range(total):
        group = imgs[n * k:(n + 1) * k]
        ops = [R(0, 0, W, H * .108, "0277AB"),
               T(o["header"], W * .025, H * .02, W * .84, H * .07, 22, "FFFFFF", True),
               ("image", o["logo"], W - H * .1, H * .014, H * .08, H * .08, "fit")]
        for label, cx, color in (("BEFORE", W * .25, "C0201F"), ("AFTER", W * .75, "1B8A3A")):
            bw = W * .15
            ops += [R(cx - bw / 2, H * .12, bw, H * .056, color),
                    T(label, cx - bw / 2, H * .127, bw, H * .045, 15, "FFFFFF", True, "c")]
        ops.append(R(W / 2 - .01, H * .13, .02, H * .85, "B8C2CC"))
        slots = len(group) if group else k   # extra custom pages get empty slots
        for i in range(slots):
            if group:
                ops.append(("image", group[i][0], *left[i], o["fit"]))
            else:
                ops.append(("empty", *left[i], "Add before photo here"))
            after = group[i][1] if group else None
            ops.append(("image", after, *right[i], o["fit"]) if after else ("slot", i, *right[i]))
        slides.append(dict(ops=ops, content=True))
    return slides

def placed(path, x, y, w, h, mode):
    """Returns (image bytes, x, y, w, h) for stretch / fit / crop."""
    im = Image.open(path)
    if mode == "fit":
        r = min(w / im.width, h / im.height)
        nw, nh = im.width * r, im.height * r
        x, y, w, h = x + (w - nw) / 2, y + (h - nh) / 2, nw, nh
    elif mode == "crop":
        im = ImageOps.fit(im, (im.width, max(1, round(im.width * h / w)))) if im.width / im.height < w / h \
            else ImageOps.fit(im, (max(1, round(im.height * w / h)), im.height))
    buf = io.BytesIO()
    if im.mode in ("RGBA", "LA", "P"):
        im.convert("RGBA").save(buf, "PNG")
    else:
        im.convert("RGB").save(buf, "JPEG", quality=92)
    buf.seek(0)
    return buf, x, y, w, h

def add_placeholders(layout, boxes):
    for el in list(layout.placeholders):
        el._element.getparent().remove(el._element)
    E = lambda v: int(Inches(v))
    for i, (x, y, w, h) in enumerate(boxes):
        layout.shapes._spTree.append(parse_xml(
            f'<p:sp {nsdecls("p", "a")}><p:nvSpPr><p:cNvPr id="{100+i}" name="After photo {i+1}"/>'
            f'<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="pic" sz="quarter" idx="{20+i}" hasCustomPrompt="1"/></p:nvPr></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{E(x)}" y="{E(y)}"/><a:ext cx="{E(w)}" cy="{E(h)}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="F2F4F6"/></a:solidFill>'
            f'<a:ln w="12700"><a:solidFill><a:srgbClr val="8A99A8"/></a:solidFill><a:prstDash val="dash"/></a:ln></p:spPr>'
            f'<p:txBody><a:bodyPr/><a:lstStyle><a:lvl1pPr algn="ctr"><a:buNone/><a:defRPr sz="1400"/></a:lvl1pPr></a:lstStyle>'
            f'<a:p><a:r><a:rPr lang="en-US"/><a:t>{PROMPT}</a:t></a:r></a:p></p:txBody></p:sp>'))

def write_pptx(o, dest):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(o["w"]), Inches(o["h"])
    blank, photo = prs.slide_layouts[6], prs.slide_layouts[8]   # 8 = picture layout, re-used
    for sh in list(photo.placeholders):
        sh._element.getparent().remove(sh._element)
    add_placeholders(photo, slot_boxes(o["w"], o["h"], o["per"])[1])
    photo._element.cSld.set("name", "RDA Before After")
    for spec in build_model(o):
        slide = prs.slides.add_slide(photo if spec["content"] else blank)
        keep = {20 + op[1] for op in spec["ops"] if op[0] == "slot"}
        for ph in list(slide.placeholders):
            if ph.placeholder_format.idx not in keep:
                ph._element.getparent().remove(ph._element)
        for op in spec["ops"]:
            kind = op[0]
            if kind == "rect":
                _, x, y, w, h, c = op
                sh = slide.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))
                sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor.from_string(c)
                sh.line.fill.background(); sh.shadow.inherit = False
            elif kind in ("text", "empty"):
                if kind == "empty":
                    _, x, y, w, h, t = op
                    size, c, b, a = 14, "6B7785", False, "c"
                else:
                    _, t, x, y, w, h, size, c, b, a = op
                tf = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
                tf.word_wrap = True
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.vertical_anchor = MSO_ANCHOR.TOP
                tf.text = t
                for p in tf.paragraphs:
                    p.alignment = PP_ALIGN.CENTER if a == "c" else PP_ALIGN.LEFT
                    p.font.size, p.font.bold, p.font.name = Pt(size), b, "Calibri"
                    p.font.color.rgb = RGBColor.from_string(c)
            elif kind == "image":
                buf, x, y, w, h = placed(*op[1:])
                slide.shapes.add_picture(buf, Inches(x), Inches(y), Inches(w), Inches(h))
    prs.save(dest)

def rgb(c):
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))

def wrap(text, font, size, width):
    out = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            test = f"{line} {word}".strip()
            if line and font.text_length(test, size) > width:
                out.append(line); line = word
            else:
                line = test
        out.append(line)
    return out

def write_pdf(o, dest):
    doc = pymupdf.open()
    fonts = {False: pymupdf.Font("helv"), True: pymupdf.Font("hebo")}
    def text(page, t, x, y, w, size, c, b, a):
        tw = pymupdf.TextWriter(page.rect, color=rgb(c))
        f = fonts[b]
        for i, line in enumerate(wrap(t, f, size, w)):
            off = (w - f.text_length(line, size)) / 2 if a == "c" else 0
            tw.append((x + off, y + size * (.95 + 1.2 * i)), line, font=f, fontsize=size)
        tw.write_text(page)
    for spec in build_model(o):
        page = doc.new_page(width=o["w"] * 72, height=o["h"] * 72)
        for op in spec["ops"]:
            kind = op[0]
            if kind == "rect":
                _, x, y, w, h, c = op
                page.draw_rect(pymupdf.Rect(x, y, x + w, y + h) * 72, color=None, fill=rgb(c))
            elif kind == "text":
                _, t, x, y, w, h, size, c, b, a = op
                text(page, t, x * 72, y * 72, w * 72, size, c, b, a)
            elif kind == "image":
                buf, x, y, w, h = placed(*op[1:])
                page.insert_image(pymupdf.Rect(x, y, x + w, y + h) * 72, stream=buf.read(), keep_proportion=False)
            else:
                x, y, w, h = op[1:5] if kind == "empty" else op[2:6]
                label = op[5] if kind == "empty" else PROMPT
                page.draw_rect(pymupdf.Rect(x, y, x + w, y + h) * 72, color=rgb("8A99A8"), fill=rgb("F2F4F6"), dashes="[4 3] 0")
                text(page, label, x * 72, (y + h / 2) * 72 - 8, w * 72, 12, "6B7785", False, "c")
    doc.save(dest, deflate=True, garbage=3)
