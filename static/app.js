const $ = id => document.getElementById(id);
let job = null, total = 0, timer;
function say(text, err) {
  const m = $('msg'); m.textContent = text; m.className = err ? 'err' : ''; m.hidden = false;
  clearTimeout(timer); timer = setTimeout(() => m.hidden = true, 5000);
}
async function api(url, opts) {
  let r;
  try { r = await fetch(url, opts); } catch { throw new Error('The server is not running. Start run.bat again.'); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Error ' + r.status);
  return r;
}
const DROP_TEXT = 'Drag a PDF here or click to choose';
function addCards(names) {
  $('cards').append(...names.map(n => card(n, parseInt(n.split('_')[1], 10))));
  $('preview').replaceChildren(); $('work').hidden = false; count();
}
async function upload(file) {
  if (!file) return;
  const fd = new FormData(); fd.append('pdf', file);
  $('dropText').textContent = 'Reading PDF...';
  try {
    const d = await (await api('/analyze', {method: 'POST', body: fd})).json();
    job = d.job;
    for (const k of ['header', 'cover', 'city', 'audit_date']) $(k).value = d[k];
    $('cards').replaceChildren(); addCards(d.images);
    $('dropText').textContent = `${file.name} ✔ (${d.images.length} photos)`;
  } catch (e) { $('dropText').textContent = DROP_TEXT; say(e.message, true); }
  $('pdf').value = '';
}
async function send(url, files, extra) {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  for (const [k, v] of Object.entries(extra)) fd.append(k, v);
  say('Uploading...');
  return (await api(url, {method: 'POST', body: fd})).json();
}
const note = d => [d.skipped && `${d.skipped} unreadable file(s) skipped.`, d.extra && `${d.extra} extra photo(s) not used.`].filter(Boolean).join(' ');
async function addBefore(files) {
  try {
    const d = await send('/before', files, job ? {job} : {});
    job = d.job; addCards(d.images);
    say(`${d.images.length} before photo(s) added. ${note(d)}`);
  } catch (e) { say(e.message, true); }
}
async function addAfter(files, ids) {
  try {
    const d = await send(`/after/${job}`, files, {ids: ids.join(',')});
    d.saved.forEach(([i, name]) => show(i, name));
    say(`${d.saved.length} after photo(s) added. ${note(d)}`);
  } catch (e) { say(e.message, true); }
}
function card(name, i) {
  const c = document.createElement('div'); c.className = 'card';
  c.innerHTML = `<label><input type="checkbox" checked data-i="${i}"> Photo ${i + 1}</label><div class="pair">
    <img src="/file/${job}/${name}" alt="Before ${i + 1}"><label class="add"><span>+ After photo</span><input type="file" accept="image/*" hidden></label></div>
    <button class="small" hidden>Remove after photo</button>`;
  c.querySelector('[type=file]').onchange = e => { if (e.target.files[0]) addAfter([e.target.files[0]], [i]); e.target.value = ''; };
  c.querySelector('button').onclick = async () => {
    try { await api(`/after/${job}/${i}`, {method: 'DELETE'}); show(i, null); } catch (e) { say(e.message, true); }
  };
  c.querySelector('[type=checkbox]').onchange = count;
  return c;
}
function show(i, name) {
  const c = $('cards').children[i];
  c.querySelector('.add img')?.remove();
  c.querySelector('.add span').hidden = !!name;
  c.querySelector('button').hidden = !name;
  if (name) { const img = new Image(); img.alt = 'After ' + (i + 1); img.src = `/file/${job}/${name}?t=${Date.now()}`; c.querySelector('.add').append(img); }
}
const selected = () => [...document.querySelectorAll('#cards [type=checkbox]:checked')].map(x => +x.dataset.i);
function count() {
  const n = selected().length, per = +$('per').value, need = Math.ceil(n / per), want = +$('pages').value;
  let t = `${n} photos, ${want || need} photo slides.`;
  if (want && want < need) t += ` ⚠ ${n - want * per} photo(s) will be left out.`;
  if (want > need) t += ` ${want - need} empty slide(s) will be added.`;
  $('count').textContent = t;
}
$('per').onchange = count; $('pages').oninput = count;
$('size').onchange = () => document.querySelectorAll('.custom').forEach(x => x.hidden = $('size').value !== 'custom');
$('pdf').onchange = e => upload(e.target.files[0]);
for (const [cls, run] of [['.beforeInput', f => addBefore(f)], ['.afterInput', f => addAfter(f, selected())]])
  document.querySelectorAll(cls).forEach(input => input.onchange = async () => {
    if (input.files.length) await run([...input.files]);
    input.value = '';
  });
$('clearAfter').onclick = () => document.querySelectorAll('#cards .card button:not([hidden])').forEach(b => b.click());
const drop = $('drop');
drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); upload(e.dataTransfer.files[0]); };
document.querySelectorAll('[data-kind]').forEach(btn => btn.onclick = async () => {
  const kind = btn.dataset.kind, body = {selected: selected(), show_cover: !!$('show_cover').value};
  for (const k of ['header', 'cover', 'city', 'audit_date', 'closure_date', 'per', 'pages', 'size', 'width', 'height', 'fit']) body[k] = $(k).value;
  btn.disabled = true; say('Creating...');
  try {
    const r = await api(`/make/${job}/${kind}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (kind === 'preview') {
      const d = await r.json();
      $('preview').replaceChildren(...d.pages.map(src => Object.assign(new Image(), {src, alt: 'Slide preview'})));
    } else {
      const name = /filename="?([^";]+)/.exec(r.headers.get('Content-Disposition'))?.[1] || 'RDA.' + kind;
      const a = Object.assign(document.createElement('a'), {href: URL.createObjectURL(await r.blob()), download: name});
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }
    say('Done ✔');
  } catch (e) { say(e.message, true); }
  btn.disabled = false;
});
