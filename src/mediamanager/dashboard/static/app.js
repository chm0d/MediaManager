/* MediaManager dashboard */
const $ = (id) => document.getElementById(id);
const FOLDERS_KEY = 'mediamanager.folders';
const LAYOUT_KEY = 'mediamanager.layout';
const currentFolder = document.body.dataset.folder;
let scanning = false;

function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    svg.setAttribute('class', 'i');
    svg.setAttribute('aria-hidden', 'true');
    use.setAttribute('href', '#' + name);
    svg.append(use);
    return svg;
}

function element(tag, className, ...children) {
    const el = document.createElement(tag);
    el.className = className;
    if (tag === 'button') el.type = 'button';
    el.append(...children);
    return el;
}

async function postJson(url, body) {
    const resp = await fetch(url, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || 'The server reported an error.');
    return data;
}

// ── Folders in the sidebar (remembered by this browser) ─────────────
function loadFolders() {
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(FOLDERS_KEY)); } catch { /* start empty */ }
    saved = Array.isArray(saved) ? saved.filter((f) => typeof f === 'string') : [];
    if (currentFolder && !saved.includes(currentFolder)) saved.push(currentFolder);
    return saved;
}

function saveFolders(folders) {
    try { localStorage.setItem(FOLDERS_KEY, JSON.stringify(folders)); } catch { /* private mode */ }
}

function renderFolders() {
    const folders = loadFolders();
    $('driveList').replaceChildren(...folders.map((path) => {
        const active = path === currentFolder;
        const name = element('b', '', path.split('/').filter(Boolean).pop() || path);
        const text = element('span', 'drive-text', name, element('small', '', path));
        const open = element('button', 'drive-btn', icon('i-folder'), text);
        open.title = path;
        open.addEventListener('click', () => { if (active) location.href = '/'; else scan(path); });

        const row = element('div', active ? 'drive active' : 'drive', open);
        if (!active) {
            const remove = element('button', 'icon-btn drive-remove', icon('i-close'));
            remove.title = 'Take off this list (files are not touched)';
            remove.setAttribute('aria-label', 'Take ' + path + ' off this list');
            remove.addEventListener('click', () => {
                saveFolders(loadFolders().filter((f) => f !== path));
                renderFolders();
            });
            row.append(remove);
        }
        return row;
    }));
}

function note(message, isError) {
    $('driveNote').hidden = false;
    $('driveNote').classList.toggle('error', Boolean(isError));
    $('driveNote').firstElementChild.textContent = message;
}

async function scan(path) {
    if (scanning) return;
    scanning = true;
    $('rescanBtn').disabled = true;
    $('rescanBtn').classList.add('turning');
    note('Scanning. Large folders take a while.');
    try {
        await postJson('/api/scan', {path});
        const folders = loadFolders();
        saveFolders(folders.includes(path) ? folders : [...folders, path]);
        location.href = '/';
    } catch (err) {
        note(err.message, true);
        scanning = false;
        $('rescanBtn').disabled = !currentFolder;
        $('rescanBtn').classList.remove('turning');
    }
}

// ── Folder picker ───────────────────────────────────────────────────
let pickerDone = null; // What to do with the chosen folder
let pickerParent = null;
let pickerRequest = 0;

async function loadDir(path) {
    const request = ++pickerRequest;
    const list = $('pickerList');
    $('pickBtn').disabled = true;
    let data;
    try {
        const resp = await fetch('/api/browse?path=' + encodeURIComponent(path));
        data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'This folder cannot be opened.');
    } catch (err) {
        if (request === pickerRequest) list.replaceChildren(element('p', 'picker-note', err.message));
        return;
    }
    if (request !== pickerRequest) return;

    pickerParent = data.parent;
    $('pathInput').value = data.current;
    $('upBtn').disabled = data.parent === null;
    $('pickBtn').disabled = false;
    const base = data.current.endsWith('/') ? data.current : data.current + '/';
    list.replaceChildren(...data.dirs.map((name) => {
        const item = element('button', 'picker-item', icon('i-folder'), element('span', '', name));
        item.addEventListener('click', () => loadDir(base + name));
        return item;
    }));
    if (!data.dirs.length) list.append(element('p', 'picker-note', 'No folders inside this one.'));
    list.scrollTop = 0;
}

function openPicker(title, button, start, done) {
    $('browseTitle').textContent = title;
    $('pickBtn').textContent = button;
    pickerDone = done;
    $('browseModal').showModal();
    loadDir(start);
}

document.querySelectorAll('#browseBtn, [data-browse]').forEach((b) => b.addEventListener('click', () => {
    openPicker('Add a folder', 'Scan this folder', currentFolder || '/Volumes', scan);
}));
$('upBtn').addEventListener('click', () => { if (pickerParent !== null) loadDir(pickerParent); });
$('pathForm').addEventListener('submit', (e) => { e.preventDefault(); loadDir($('pathInput').value.trim() || '/'); });
$('pathInput').addEventListener('input', () => { $('pickBtn').disabled = true; });
$('pickBtn').addEventListener('click', () => { $('browseModal').close(); pickerDone($('pathInput').value); });
$('rescanBtn').addEventListener('click', () => scan(currentFolder));

document.querySelectorAll('dialog').forEach((dialog) => {
    dialog.addEventListener('click', (e) => {
        if (e.target === dialog || e.target.closest('[data-close]')) dialog.close();
    });
});

// ── Library ─────────────────────────────────────────────────────────
function setLayout(layout) {
    $('videoContainer')?.classList.toggle('list', layout === 'list');
    document.querySelectorAll('[data-layout]').forEach((b) => {
        b.setAttribute('aria-pressed', String(b.dataset.layout === layout));
    });
}

document.querySelectorAll('[data-layout]').forEach((b) => b.addEventListener('click', () => {
    setLayout(b.dataset.layout);
    try { localStorage.setItem(LAYOUT_KEY, b.dataset.layout); } catch { /* private mode */ }
}));

document.addEventListener('keydown', (e) => {
    if (e.key === '/' && $('searchInput') && !e.target.closest('input, dialog')) {
        e.preventDefault();
        $('searchInput').focus();
    }
});

const thumbs = new IntersectionObserver((entries) => {
    entries.filter((entry) => entry.isIntersecting).forEach(({target}) => {
        thumbs.unobserve(target);
        target.addEventListener('load', () => target.classList.add('loaded'));
        target.addEventListener('error', () => target.remove());
        target.src = target.dataset.src;
    });
}, {rootMargin: '200px'});
document.querySelectorAll('.thumb').forEach((img) => thumbs.observe(img));

// ── Organize ────────────────────────────────────────────────────────
function organizeStatus(message, kind) {
    $('organizeStatus').className = 'tools-text ' + (kind || '');
    $('organizeStatus').textContent = message;
}

async function organize(dryRun, move) {
    $('testBtn').disabled = $('organizeBtn').disabled = $('moveBtn').disabled = true;
    organizeStatus(dryRun ? 'Checking…' : 'Moving files. Keep this page open.');
    try {
        const {completed, skipped, copying, tidied, problems} = await postJson('/api/organize', {
            dry_run: dryRun,
            copy: !dryRun && Boolean($('copyToo')?.checked),
            move: Boolean(move),
        });
        if (dryRun) {
            organizeStatus(`Dry run: ${completed} files would be organized. Nothing was moved.`, 'done');
        } else {
            const left = skipped ? ` ${skipped} skipped; see the server log for why.` : '';
            const tidy = tidied ? ` ${tidied} leftover folders put in purge/delete.` : '';
            organizeStatus(`${completed} files organized.${left}${tidy}${problems.map((p) => ` ${p}.`).join('')}${copying ? ` Copying to the library.` : ''}`, skipped || problems.length ? 'error' : 'done');
            watchCopy();
            return; // The list is used up, so the buttons stay off
        }
    } catch (err) {
        organizeStatus(err.message, 'error');
    }
    $('testBtn').disabled = $('organizeBtn').disabled = $('moveBtn').disabled = false;
}

if ($('organizeBtn')) {
    $('testBtn').addEventListener('click', () => organize(true));
    $('organizeBtn').addEventListener('click', () => $('organizeModal').showModal());
    $('confirmBtn').addEventListener('click', () => { $('organizeModal').close(); organize(false); });
}

// ── Copying and moving to the library ───────────────────────────────
function confirmMove(text, run) {
    if ($('moveText')) {
        $('moveText').textContent = text + ' No file is deleted. Files already in the library are never replaced.';
        $('confirmMoveBtn').onclick = () => { $('moveModal').close(); run(); };
    }
    $('moveModal').showModal();
}

$('moveBtn')?.addEventListener('click', () => {
    confirmMove('This gives the files on every page of this list their new names, then puts their whole movie and show folders in the library.', () => organize(false, true));
});
$('moveOrganizedBtn')?.addEventListener('click', () => {
    confirmMove('This puts the whole folder of every organized movie and show in the library.', () => transfer(true));
});

let copyTimer = null;
let sawCopyRunning = false;

async function watchCopy() {
    clearTimeout(copyTimer);
    let copy;
    try {
        copy = await (await fetch('/api/copy')).json();
    } catch {
        copyTimer = setTimeout(watchCopy, 5000);
        return;
    }
    sawCopyRunning = sawCopyRunning || copy.running;
    // A finished copy stays visible on the page that saw it, or while it has problems
    $('copyBox').hidden = !copy.summary || !(sawCopyRunning || copy.problems.length);
    if (copy.summary) {
        $('copyText').textContent = copy.summary;
        $('copyBar').value = copy.percent;
        $('copyBar').hidden = $('copyDetail').hidden = $('copyCancelBtn').hidden = !copy.running;
        const parts = copy.detail ? [`${copy.percent}%, ${copy.detail}`, copy.speed, copy.time_left] : ['', '', ''];
        [...$('copyDetail').children].forEach((span, i) => { span.textContent = parts[i]; });
        $('copyProblems').replaceChildren(...copy.problems.map((p) => element('li', '', p)));
    }
    if (copy.running) copyTimer = setTimeout(watchCopy, 1000);
}

$('copyCancelBtn').addEventListener('click', () => {
    postJson('/api/copy/cancel', {}).then(watchCopy, (err) => { $('copyText').textContent = err.message; });
});

async function transfer(move) {
    $('copyStatus').className = 'tools-text';
    $('copyStatus').textContent = '';
    try {
        await postJson('/api/copy', {move});
        sawCopyRunning = true;
        watchCopy();
    } catch (err) {
        $('copyStatus').className = 'tools-text error';
        $('copyStatus').textContent = err.message;
    }
}

$('copyBtn')?.addEventListener('click', () => transfer(false));

// ── Settings ────────────────────────────────────────────────────────
document.querySelectorAll('[data-choose]').forEach((b) => b.addEventListener('click', () => {
    const input = $(b.dataset.choose);
    openPicker('Choose a folder', 'Use this folder', input.value || '/Volumes', (path) => { input.value = path; });
}));

$('settingsForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const status = $('settingsStatus');
    try {
        await postJson('/api/settings', {
            movies_dir: $('moviesDir').value,
            tv_dir: $('tvDir').value,
            purge_dir: $('purgeDir').value,
            copy_after: $('copyAfter').checked,
        });
        status.className = 'tools-text done';
        status.textContent = 'Saved.';
    } catch (err) {
        status.className = 'tools-text error';
        status.textContent = err.message;
    }
});

watchCopy();

// ── Storage: details of sleeping drives come later ──────────────────
if ($('storage')?.dataset.complete === 'no') {
    fetch('/storage?details=1').then((resp) => resp.text()).then((html) => {
        const full = new DOMParser().parseFromString(html, 'text/html').getElementById('storage');
        if (full) $('storage').replaceWith(full);
    }).catch(() => { /* the space is shown already */ });
}

let layout = 'grid';
try { layout = localStorage.getItem(LAYOUT_KEY) || 'grid'; } catch { /* private mode */ }
setLayout(layout);
renderFolders();
// On phones the sections scroll sideways; keep the current one in view
const currentSection = document.querySelector('.folder[aria-current]');
function showCurrentSection() {
    if (currentSection) currentSection.parentElement.scrollLeft = currentSection.offsetLeft - 60;
}
showCurrentSection();
window.addEventListener('load', showCurrentSection); // Widths are final once the font is in
