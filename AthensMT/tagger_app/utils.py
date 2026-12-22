import threading
import openai
import pandas as pd
import numpy as np
import os
import platform
import re
import shutil
import subprocess
import time
import json
import base64
import uuid
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime
from django.core.cache import cache
from django.conf import settings

LLM_CACHE_KEYS = {
    "requests": "llm_request_count",
    "total_time": "llm_total_inference_time",
}
IMAGE_CACHE_KEYS = {
    "requests": "img_request_count",
    "total_time": "img_total_inference_time",
}

_base = os.path.dirname(os.path.abspath(__file__))
CONNECTIONS_CSV       = os.path.join(_base, '..', 'connections.csv')
IMAGE_CONNECTIONS_CSV = os.path.join(_base, '..', 'image_connections.csv')
PROJECTS_CSV          = os.path.join(_base, '..', 'projects.csv')
STATS_CSV             = os.path.join(_base, '..', 'stats.csv')
RAG_PROJECTS_JSON     = os.path.join(_base, '..', 'rag_projects.json')

PAUSE_FLAGS = {}     # session_key -> bool  (True = paused)
PROGRESS_STATUS = {} # session_key -> dict
CANCEL_FLAGS = {}    # session_key -> bool  (True = stop ASAP, e.g. project was deleted)

_run_claim_lock = threading.Lock()


def new_run_progress(project_id, done=0, total=0):
    """The PROGRESS_STATUS entry of a run that has just started."""
    return {
        "done":        done,
        "total":       total,
        "status":      "running",
        "tagged_file": "",
        "start_time":  time.time(),
        "last_update": time.time(),
        "live_logs":   [],
        # Cumulative {out_col: {value: count}} across the whole run (not
        # capped like live_logs) — lets the progress endpoint report a
        # live categorical breakdown for low-cardinality output columns
        # (YES/NO, 0/1, A/B/C…) while a run is still in flight.
        "column_stats": {},
        "project_id":  project_id,
        "prompt_tokens":     0,
        "completion_tokens": 0,
        "llm_time_sec":      0.0,
        # T01: cells left empty because their LLM call failed (or because
        # they depend on a failed cell) — surfaced by the progress
        # endpoint and the tagging page's "Done, N cells failed".
        "failed_cells": 0,
    }


def live_run_key(project_id):
    """Session key of the run still working on this project, or None."""
    if not project_id:
        return None
    for key, ps in list(PROGRESS_STATUS.items()):
        if ps.get('project_id') == project_id and is_live_status(ps.get('status')):
            return key
    return None


def is_live_status(status):
    status = str(status or '')
    return status not in ('finished', 'cancelled') and not status.startswith('error')


def claim_run(session_key, project_id):
    """Reserve the project for a run that is about to start.

    Returns the session key of the run still working on this project, from
    any browser, and reserves nothing. Otherwise registers `session_key`
    before its thread exists, so a second request cannot slip in between,
    and returns None."""
    with _run_claim_lock:
        live_key = live_run_key(project_id)
        if live_key:
            return live_key
        PROGRESS_STATUS[session_key] = new_run_progress(project_id)
    return None


# Sentinel stored in a tag's InputColumns when the user explicitly picks zero
# context columns (the "None" chip-picker button) — distinct from '' (unset),
# which means "no override, fall through to the globally-selected columns".
NO_CONTEXT_COLUMNS = '__NONE__'

_stats_lock    = threading.Lock()
_projects_lock = threading.Lock()

# Used until a connection is saved on the Connections page: Ollama on this
# machine. Nothing site-specific belongs here (issue #1).
_DEFAULT_CONNECTION = {
    'host': 'localhost',
    'port': '11434',
    'model': 'gemma3:27b',
    'embedding_model': '',
}

# Fallback SD server if image_connections.csv is empty (local server on localhost).
_DEFAULT_IMAGE_CONNECTION = {
    'host':  getattr(settings, 'SD_SERVER_DEFAULT', {}).get('host', 'localhost'),
    'port':  getattr(settings, 'SD_SERVER_DEFAULT', {}).get('port', '7860'),
    'model': '',
}

# Image generation can take a while (large models / many steps).
SD_TIMEOUT = 600

# T01: a text-mode run stops with an 'error: model server not answering: …'
# status once this many LLM calls fail consecutively — five in a row against a
# dead server is a stopped server, not bad luck, and burning the whole file
# one timeout at a time helps nobody.
MAX_CONSECUTIVE_LLM_FAILURES = 5

# Auto-retry budget for a single tag's image generation during a tagging run.
# One extra attempt or two is cheap insurance against transient failures (a
# dropped connection, the SD server momentarily busy, or the known
# blank-image decode glitch below) without turning a genuinely bad config
# (missing model, bad params) into a slow 3x-timeout failure — those don't
# match _TRANSIENT_IMAGE_ERROR_MARKERS so they still fail on the first try.
IMAGE_GEN_MAX_ATTEMPTS = 3
IMAGE_GEN_RETRY_DELAY_SEC = 1.5

# Substrings (matched case-insensitively) that mark an image-generation
# failure as worth auto-retrying. 'decode/precision failure' is sd_server's
# own wording for the blank-image safety net in models.py's _looks_blank
# (a known MPS/float16 NaN-decode bug that produces a solid-color image
# instead of raising) — that failure is transient by nature, so retrying
# with a fresh seed is the right first move rather than surfacing it as a
# row error the user has to notice and retry by hand.
_TRANSIENT_IMAGE_ERROR_MARKERS = (
    'decode/precision failure',
    'timed out',
    'timeout',
    'connection refused',
    'connection reset',
    'remote end closed',
    'bad gateway',
    'service unavailable',
    'temporarily unavailable',
)


def _is_transient_image_error(err):
    """Whether an image-generation error is worth an automatic retry (a
    passing glitch) rather than a permanent misconfiguration (bad model id,
    invalid params, OOM) that would just fail the same way again."""
    err_l = (err or '').lower()
    return any(marker in err_l for marker in _TRANSIENT_IMAGE_ERROR_MARKERS)


STYLE_PRESETS_PATH = os.path.join(_base, 'style_presets.json')
CONFIG_GUIDE_PATH = os.path.join(_base, 'odt_config_guide.md')


def load_config_guide_markdown():
    """The downloadable "AI Config Guide" — a static Markdown doc explaining
    ODT and the config-file schema, meant to be handed to a large LLM
    alongside a few sample data rows so it can design a tag config. Static
    content, edited directly at CONFIG_GUIDE_PATH — no templating needed."""
    with open(CONFIG_GUIDE_PATH, encoding='utf-8') as f:
        return f.read()


def read_csv_safe(path, **kwargs):
    """Read a user-supplied CSV trying common encodings before giving up.

    Uploaded files are frequently exported from Excel as Windows-1252/Latin-1
    rather than UTF-8, which raises UnicodeDecodeError with plain read_csv.
    """
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            return pd.read_csv(path, encoding=encoding, **kwargs)
        except UnicodeDecodeError:
            continue
    # latin-1 maps every byte 0-255, so this line is effectively unreachable,
    # but fall back to it explicitly with replacement as a last resort.
    return pd.read_csv(path, encoding='latin-1', encoding_errors='replace', **kwargs)


def convert_upload_to_csv(path):
    """If an uploaded file is actually an Excel workbook, convert it to CSV.

    The upload form's file picker only suggests .csv (accept=".csv"), but
    browsers let users pick "All files" and select an .xlsx/.xls export
    instead. Reading that binary data as text raises UnicodeDecodeError, so
    detect the real file type from its signature (not just its extension)
    and transparently convert it, returning the (possibly new) path.
    """
    try:
        with open(path, 'rb') as f:
            sig = f.read(8)
    except OSError:
        return path

    is_xlsx = sig[:4] == b'PK\x03\x04'
    is_xls  = sig[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
    if not (is_xlsx or is_xls):
        return path

    df = pd.read_excel(path)
    new_path = os.path.splitext(path)[0] + '.csv'
    df.to_csv(new_path, index=False)
    if os.path.normpath(new_path) != os.path.normpath(path):
        os.remove(path)
    return new_path


# ─── Connections ─────────────────────────────────────────────────────────────

def load_connections():
    path = os.path.normpath(CONNECTIONS_CSV)
    if not os.path.exists(path):
        return []
    try:
        df = pd.read_csv(path)
        if not {'host', 'port', 'model', 'last_used'}.issubset(df.columns):
            return []
        df['port'] = df['port'].astype(str)
        # Embedding model (for retrieval/grounding) — older registries predate
        # this column; default it to '' rather than treating the file as
        # unreadable, same pattern as the project-mode column below.
        if 'embedding_model' in df.columns:
            df['embedding_model'] = df['embedding_model'].fillna('').astype(str)
        else:
            df['embedding_model'] = ''
        return df.sort_values('last_used', ascending=False).to_dict('records')
    except Exception as e:
        print(f"Error loading connections: {e}")
        return []


def save_connection(host, port, model, embedding_model=''):
    path = os.path.normpath(CONNECTIONS_CSV)
    connections = load_connections()
    port = str(port)
    existing = next(
        (c for c in connections if c['host'] == host and str(c['port']) == port and c['model'] == model),
        None
    )
    if existing:
        existing['last_used'] = datetime.now().isoformat()
        existing['embedding_model'] = embedding_model
    else:
        connections.insert(0, {'host': host, 'port': port, 'model': model,
                               'embedding_model': embedding_model,
                               'last_used': datetime.now().isoformat()})
    connections.sort(key=lambda x: x['last_used'], reverse=True)
    pd.DataFrame(connections).to_csv(path, index=False)
    return connections


def get_active_connection():
    connections = load_connections()
    return connections[0] if connections else dict(_DEFAULT_CONNECTION)


def get_llm_client(conn=None):
    conn = conn or get_active_connection()
    client = openai.OpenAI(base_url=f"http://{conn['host']}:{conn['port']}/v1", api_key='ollama')
    return client, conn['model']


def get_llm_server_status(timeout=4):
    """Live Ollama status — which model is actually resident in memory right
    now (native /api/ps, not the OpenAI-compat /v1 surface used for tagging
    calls), for the tagging page's status panel (text mode). Returns {} if
    the host is unreachable rather than raising, since this backs a display."""
    conn = get_active_connection()
    url = f"http://{conn['host']}:{conn['port']}/api/ps"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception:
        return {}


def embed_texts(texts, embedding_model, conn=None, timeout=60):
    """Batch-embed `texts` via Ollama's native /api/embed endpoint, using the
    same host/port already configured for tagging — retrieval never talks to
    a separate service. Returns a list of float vectors, one per input text."""
    conn = conn or get_active_connection()
    url = f"http://{conn['host']}:{conn['port']}/api/embed"
    payload = {'model': embedding_model, 'input': list(texts)}
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        # Ollama puts the actually useful message in the response body (e.g.
        # "this model does not support embeddings") — str(e) alone is just
        # "HTTP Error 501: Not Implemented", which loses it.
        try:
            detail = json.loads(e.read().decode('utf-8')).get('error', str(e))
        except Exception:
            detail = str(e)
        raise RuntimeError(f"Embedding request failed: {detail}") from e
    except urllib.error.URLError as e:
        # Ollama not running, wrong host/port, firewall, etc. — the raw
        # "<urlopen error [Errno 61] Connection refused>" isn't actionable
        # on its own, so name the host/port actually being tried.
        raise RuntimeError(
            f"Could not reach Ollama at {conn['host']}:{conn['port']} ({e.reason}). "
            f"Check it's running and that the host/port in the Connection Editor are correct."
        ) from e
    return result.get('embeddings', [])


# ─── LLM model catalog (Ollama) ───────────────────────────────────────────────
#
# Ollama itself hosts and serves models (no separate downloader process needed
# like sd_server) — ODT just needs to call its native HTTP API: /api/tags to
# see what's already pulled, /api/pull to fetch a new one, /api/delete to
# remove one. There's no public "search the whole library" API, so — mirroring
# sd_server's catalog.json for image models — a curated, hand-maintained list
# of well-known chat and embedding models lives in llm_catalog.json, each
# tagged with an approximate download size and the VRAM needed to run it at
# full GPU speed. Anything already pulled but missing from the curated list
# (or vice versa) is reconciled at request time in get_llm_models().

LLM_CATALOG_PATH = os.path.join(_base, 'llm_catalog.json')

# Ollama's own pull can take a very long time for large models on a slow
# link; individual reads reset this timeout, so it only trips on a genuine
# stall, not on total download duration.
LLM_PULL_STALL_TIMEOUT = 60

_llm_jobs = {}
_llm_jobs_lock = threading.Lock()


def load_llm_catalog():
    try:
        with open(LLM_CATALOG_PATH) as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading LLM catalog: {e}")
        return []


def _nvidia_smi_query():
    """Best-effort NVIDIA VRAM query via nvidia-smi — no extra Python
    dependency, returns None on any failure (not installed, no GPU, etc.)."""
    try:
        out = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,memory.total,memory.free',
             '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=4,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return None
        name, total_mb, free_mb = [p.strip() for p in out.stdout.strip().splitlines()[0].split(',')]
        return {'name': name, 'total_mb': int(float(total_mb)), 'free_mb': int(float(free_mb))}
    except Exception:
        return None


def _system_ram_mb():
    try:
        return int(os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / (1024 * 1024))
    except (AttributeError, ValueError, OSError):
        pass
    try:  # Windows has no sysconf — fall back to the Win32 API via ctypes.
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                       ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                       ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                       ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                       ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
        return int(stat.ullTotalPhys / (1024 * 1024))
    except Exception:
        return 0


def get_llm_host_capability():
    """Best-effort GPU/RAM detection for the machine ODT itself is running
    on — no torch dependency (AthensMT deliberately has none; that's what
    sd_server is for). This is NOT necessarily the machine running Ollama:
    if Ollama is on a remote host, its API has no endpoint to report that
    box's hardware, so the UI labels this clearly and falls back to
    disk/VRAM guidance rather than hard-blocking anything."""
    info = {
        'backend':       'cpu',
        'device_name':   None,
        'vram_total_mb': 0,
        'vram_free_mb':  0,
        'ram_mb':        _system_ram_mb(),
        'platform':      platform.platform(),
        'warning':       '',
    }

    system = platform.system()
    if system == 'Darwin':
        try:
            brand = subprocess.run(
                ['sysctl', '-n', 'machdep.cpu.brand_string'],
                capture_output=True, text=True, timeout=3,
            ).stdout.strip()
        except Exception:
            brand = ''
        if platform.machine() == 'arm64':
            # Apple Silicon: unified memory shared between CPU and GPU —
            # system RAM is the real VRAM ceiling (same proxy sd_server's
            # capability.py uses for MPS).
            info['backend']       = 'mps'
            info['device_name']   = brand or 'Apple Silicon'
            info['vram_total_mb'] = info['ram_mb']
            info['vram_free_mb']  = info['ram_mb']
        else:
            info['device_name'] = brand or 'Intel Mac'
            info['warning'] = 'Intel Mac — no GPU acceleration for Ollama; models run on CPU.'
    elif system in ('Linux', 'Windows'):
        nv = _nvidia_smi_query()
        if nv:
            info['backend']       = 'cuda'
            info['device_name']   = nv['name']
            info['vram_total_mb'] = nv['total_mb']
            info['vram_free_mb']  = nv['free_mb']
        else:
            info['warning'] = ('No NVIDIA GPU detected (nvidia-smi unavailable) — models will '
                               'run on CPU unless another accelerator is configured.')
    else:
        info['warning'] = f"Unrecognized platform '{system}' — capability detection skipped."

    return info


def _ollama_models_dir():
    """Where Ollama stores pulled model blobs, for the disk-space check.
    Respects OLLAMA_MODELS if set (same env var Ollama itself reads), same
    caveat as capability detection: only accurate if Ollama runs on this
    machine."""
    override = os.environ.get('OLLAMA_MODELS')
    if override:
        return override
    return os.path.join(os.path.expanduser('~'), '.ollama', 'models')


def get_llm_disk_usage():
    return get_disk_usage(_ollama_models_dir())


def get_ollama_tags(conn=None, timeout=6):
    """Models already pulled on the active Ollama server. Raises on
    transport/HTTP errors — callers treat that as 'server unreachable',
    same pattern as the SD server calls below."""
    conn = conn or get_active_connection()
    url = f"http://{conn['host']}:{conn['port']}/api/tags"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode('utf-8'))
    return data.get('models', [])


def get_llm_models():
    """Curated catalog (chat + embedding) merged with what's actually
    pulled on the active Ollama server, each entry annotated with whether
    it fits this machine's VRAM (fast) or only system RAM (slow CPU
    fallback — Ollama still runs it, just not accelerated)."""
    conn = get_active_connection()
    cap = get_llm_host_capability()
    vram = cap.get('vram_total_mb') or 0
    ram = cap.get('ram_mb') or 0

    tags = get_ollama_tags(conn)
    downloaded_by_name = {t['name']: t for t in tags}
    # Ollama accepts pulling/using a bare name (e.g. "mistral") that then
    # resolves to "mistral:latest" once pulled — match either form so a
    # catalog entry doesn't show as "not downloaded" after a successful pull.
    downloaded_bare = {name.split(':')[0]: t for name, t in downloaded_by_name.items()}

    def _annotate(entry, min_vram_mb):
        # A model needs roughly its own weight size in memory whether that
        # memory is VRAM or system RAM; RAM fallback gets extra headroom for
        # OS + KV cache since it has no dedicated allocator the way a GPU does.
        entry['fits_vram'] = bool(vram) and vram >= min_vram_mb
        entry['fits_ram']  = bool(ram) and ram >= min_vram_mb * 1.15
        if entry['fits_vram']:
            entry['fit'] = 'gpu'
        elif entry['fits_ram']:
            entry['fit'] = 'cpu_slow'
        else:
            entry['fit'] = 'insufficient'
        return entry

    catalog = load_llm_catalog()
    catalog_ids = {m['id'] for m in catalog}
    chat_models, embedding_models = [], []

    for m in catalog:
        entry = dict(m)
        tag = downloaded_by_name.get(m['id']) or downloaded_bare.get(m['id'])
        entry['downloaded'] = tag is not None
        if tag:
            # Prefer the server's real reported size/quant over the catalog estimate.
            entry['size_bytes'] = tag.get('size') or entry.get('size_bytes')
            details = tag.get('details') or {}
            entry['quantization_level'] = details.get('quantization_level')
            entry['parameter_size'] = details.get('parameter_size') or entry.get('parameter_size')
        _annotate(entry, entry.get('min_vram_mb', 0))
        (embedding_models if m.get('kind') == 'embedding' else chat_models).append(entry)

    # Surface anything pulled locally that isn't in the curated catalog —
    # unknown VRAM need, so treat it as already proven runnable on this server.
    for name, tag in downloaded_by_name.items():
        bare = name.split(':')[0]
        if name in catalog_ids or bare in catalog_ids:
            continue
        details = tag.get('details') or {}
        family = (details.get('family') or '').lower()
        is_embedding = 'embed' in name.lower() or 'bert' in family or 'embed' in family
        extra = _annotate({
            'id': name, 'label': name, 'kind': 'embedding' if is_embedding else 'chat',
            'family': details.get('family') or '', 'parameter_size': details.get('parameter_size'),
            'context_length': None, 'min_vram_mb': 0, 'size_bytes': tag.get('size'),
            'quantization_level': details.get('quantization_level'),
            'downloaded': True,
            'notes': 'Found on the Ollama server — not in the curated catalog.',
        }, 0)
        (embedding_models if is_embedding else chat_models).append(extra)

    return {'capability': cap, 'chat_models': chat_models, 'embedding_models': embedding_models}


def start_llm_model_download(model_id, catalog_size_bytes=None, conn=None):
    conn = conn or get_active_connection()
    job_id = str(uuid.uuid4())
    with _llm_jobs_lock:
        _llm_jobs[job_id] = {
            'state': 'queued', 'model_id': model_id, 'message': 'Queued.',
            'progress': None, 'bytes_done': 0, 'bytes_total': catalog_size_bytes or 0,
            'speed_bps': None, 'eta_seconds': None,
        }
    threading.Thread(target=_run_llm_download, args=(job_id, model_id, conn, catalog_size_bytes),
                     daemon=True).start()
    return job_id


def _llm_job_set(job_id, **kwargs):
    with _llm_jobs_lock:
        if job_id in _llm_jobs:
            _llm_jobs[job_id].update(kwargs)


def _run_llm_download(job_id, model_id, conn, catalog_size_bytes):
    """Streams Ollama's NDJSON /api/pull progress. Each layer (model blob)
    reports its own completed/total independently — there's no upfront sum
    of every layer's size, so overall progress uses the curated catalog's
    size_bytes as the denominator when known (bytes_done is a genuine
    running total across layers); otherwise only per-layer status text is
    shown, same degrade-gracefully approach as sd_server/downloader.py."""
    url = f"http://{conn['host']}:{conn['port']}/api/pull"
    payload = json.dumps({'model': model_id, 'stream': True}).encode('utf-8')
    req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'}, method='POST')

    _llm_job_set(job_id, state='downloading', message='Starting pull…')
    layer_base = 0
    current_digest = None
    current_total = 0
    speed_ts = None
    speed_bytes = 0
    speed = None

    try:
        with urllib.request.urlopen(req, timeout=LLM_PULL_STALL_TIMEOUT) as resp:
            for raw_line in resp:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line.decode('utf-8'))
                except Exception:
                    continue

                if evt.get('error'):
                    _llm_job_set(job_id, state='error', message=evt['error'])
                    return

                status_text = evt.get('status', '')
                digest = evt.get('digest')
                total = evt.get('total')
                completed = evt.get('completed')

                if digest and digest != current_digest:
                    if current_digest is not None:
                        layer_base += current_total
                    current_digest = digest
                    current_total = total or 0

                if digest and total:
                    done = layer_base + (completed or 0)
                    now = time.monotonic()
                    if speed_ts is None:
                        speed_ts, speed_bytes = now, done
                    elif now - speed_ts >= 0.5:
                        inst = max(0, done - speed_bytes) / (now - speed_ts)
                        speed = inst if speed is None else (0.3 * inst + 0.7 * speed)
                        speed_ts, speed_bytes = now, done
                    bytes_total = catalog_size_bytes or None
                    pct = min(99, int(done / bytes_total * 100)) if bytes_total else None
                    eta = int((bytes_total - done) / speed) if (speed and bytes_total and done < bytes_total) else None
                    _llm_job_set(job_id, bytes_done=done, bytes_total=bytes_total or 0,
                                progress=pct, speed_bps=speed, eta_seconds=eta, message=status_text)
                else:
                    _llm_job_set(job_id, message=status_text)

                if status_text == 'success':
                    _llm_job_set(job_id, state='complete', message='Download complete.', progress=100)
                    return
        _llm_job_set(job_id, state='complete', message='Download complete.', progress=100)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode('utf-8')).get('error', str(e))
        except Exception:
            detail = str(e)
        _llm_job_set(job_id, state='error', message=detail)
    except Exception as e:
        _llm_job_set(job_id, state='error', message=str(e))


def llm_download_status(job_id):
    with _llm_jobs_lock:
        return dict(_llm_jobs.get(job_id, {'state': 'unknown', 'message': 'No such job.'}))


def delete_llm_model(model_id, conn=None, timeout=15):
    conn = conn or get_active_connection()
    url = f"http://{conn['host']}:{conn['port']}/api/delete"
    payload = json.dumps({'model': model_id}).encode('utf-8')
    req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'}, method='DELETE')
    with urllib.request.urlopen(req, timeout=timeout):
        pass


# ─── Image backend (Stable Diffusion server) ─────────────────────────────────
#
# Mirrors the LLM connection layer above, but points at the standalone SD server
# (see sd_server/). ODT only makes plain HTTP calls — no torch/diffusers here.

def load_image_connections():
    path = os.path.normpath(IMAGE_CONNECTIONS_CSV)
    if not os.path.exists(path):
        return []
    try:
        df = pd.read_csv(path)
        if not {'host', 'port', 'model', 'last_used'}.issubset(df.columns):
            return []
        df['port'] = df['port'].astype(str)
        df['model'] = df['model'].fillna('').astype(str)
        return df.sort_values('last_used', ascending=False).to_dict('records')
    except Exception as e:
        print(f"Error loading image connections: {e}")
        return []


def save_image_connection(host, port, model=''):
    path = os.path.normpath(IMAGE_CONNECTIONS_CSV)
    connections = load_image_connections()
    port = str(port)
    existing = next(
        (c for c in connections if c['host'] == host and str(c['port']) == port and str(c.get('model', '')) == model),
        None
    )
    if existing:
        existing['last_used'] = datetime.now().isoformat()
    else:
        connections.insert(0, {'host': host, 'port': port, 'model': model,
                               'last_used': datetime.now().isoformat()})
    connections.sort(key=lambda x: x['last_used'], reverse=True)
    pd.DataFrame(connections).to_csv(path, index=False)
    return connections


def get_active_image_connection():
    connections = load_image_connections()
    return connections[0] if connections else dict(_DEFAULT_IMAGE_CONNECTION)


def _sd_base_url(conn=None):
    conn = conn or get_active_image_connection()
    return f"http://{conn['host']}:{conn['port']}"


def _sd_request(path, payload=None, method='GET', timeout=10):
    """Call the SD server. GET when payload is None, else JSON POST.
    Returns parsed JSON (dict). Raises on transport/HTTP errors."""
    url = _sd_base_url() + path
    data = None
    headers = {}
    if payload is not None or method == 'POST':
        data = json.dumps(payload or {}).encode('utf-8')
        headers['Content-Type'] = 'application/json'
        method = 'POST'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def get_image_capability(timeout=6):
    return _sd_request('/capability', timeout=timeout)


def get_image_models(timeout=10):
    return _sd_request('/models', timeout=timeout)


def start_image_download(model_id, hf_token=None, timeout=10):
    return _sd_request('/download', {'model_id': model_id, 'hf_token': hf_token or None},
                       method='POST', timeout=timeout)


def image_download_status(job_id, timeout=6):
    return _sd_request(f'/download/status?job_id={urllib.parse.quote(job_id)}', timeout=timeout)


def get_downloaded_image_models():
    """List of catalog/local models already downloaded — for the model dropdown.
    Returns [] if the SD server is unreachable."""
    try:
        data = get_image_models()
        return [m for m in data.get('models', []) if m.get('downloaded')]
    except Exception as e:
        print(f"Image models unavailable: {e}")
        return []


def get_image_loras(timeout=10):
    return _sd_request('/loras', timeout=timeout)


def get_downloaded_image_loras():
    """List of LoRAs already downloaded — for the per-tag LoRA dropdown."""
    try:
        data = get_image_loras()
        return [l for l in data.get('loras', []) if l.get('downloaded')]
    except Exception as e:
        print(f"Image LoRAs unavailable: {e}")
        return []


def start_image_lora_download(lora_id, hf_token=None, timeout=10):
    return _sd_request('/download', {'model_id': lora_id, 'hf_token': hf_token or None, 'kind': 'lora'},
                       method='POST', timeout=timeout)


def get_image_schedulers(timeout=6):
    """Curated scheduler/sampler options exposed by the SD server — for the
    per-tag scheduler dropdown. Falls back to just 'default' if unreachable."""
    try:
        data = _sd_request('/schedulers', timeout=timeout)
        return data.get('schedulers', [])
    except Exception as e:
        print(f"Image schedulers unavailable: {e}")
        return [{'key': 'default', 'label': 'Default (as shipped)'}]


def get_image_server_health(timeout=4):
    """Live SD server state — which model is actually loaded in memory right
    now. This can lag or differ from what a tag's ImageParams requests (e.g.
    right after switching the active model), so it's surfaced separately
    from the configured model on the tagging page. Returns {} if the server
    is unreachable rather than raising, since this backs a status display."""
    try:
        return _sd_request('/health', timeout=timeout)
    except Exception:
        return {}


def get_image_server_status(timeout=4):
    """Live activity feed from the SD server — current state (loading
    weights / loading LoRA / generating step N/M / idle) plus recent log
    lines, so a stuck or slow /generate call isn't a silent black box on
    the tagging page. Returns {} if the server is unreachable."""
    try:
        return _sd_request('/status', timeout=timeout)
    except Exception:
        return {}


def get_image_server_metrics(timeout=4):
    """Live CPU/RAM/GPU load on the machine running the SD server, for the
    tagging page's system-metrics panel. Returns {} if unreachable — the
    caller renders that as '—' rather than erroring."""
    try:
        return _sd_request('/metrics', timeout=timeout)
    except Exception:
        return {}


def request_image_generation_cancel(timeout=4):
    """Best-effort: ask the SD server to interrupt whatever it's doing right
    now. See sd_server's models.request_cancel for what this can and can't
    stop (an in-flight denoising loop, yes; a from_pretrained() weight load
    already in progress, no — that has no cooperative interrupt point)."""
    try:
        _sd_request('/cancel', {}, method='POST', timeout=timeout)
    except Exception:
        pass


def _human_bytes(n):
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f"{n:.0f} {unit}" if unit == 'B' else f"{n:.1f} {unit}"
        n /= 1024


def get_disk_usage(path=None):
    """Free/total space on the filesystem backing generated-image storage —
    a long image-mode run can fill a disk, so this is surfaced live on the
    tagging page. Returns None if the path can't be statted."""
    path = path or settings.MEDIA_ROOT
    try:
        total, used, free = shutil.disk_usage(path)
    except OSError:
        return None
    return {
        'free_bytes':   free,
        'total_bytes':  total,
        'free_human':   _human_bytes(free),
        'total_human':  _human_bytes(total),
        'percent_free': round(free / total * 100, 1) if total else 0,
    }


def summarize_image_run_settings(config_data, conn=None):
    """Distinct models + LoRAs declared across an image-mode run's tag
    definitions, for the tagging page's status panel — per-tag ImageParams
    can override the active connection's model, so what actually gets used
    isn't always obvious from the sidebar alone."""
    conn = conn or get_active_image_connection()
    models = set()
    loras = {}
    for d in config_data:
        try:
            params = json.loads(d.get('ImageParams') or '{}')
            if not isinstance(params, dict):
                params = {}
        except (ValueError, TypeError):
            params = {}
        model = (params.get('model') or conn.get('model') or '').strip()
        if model:
            models.add(model)
        for lora in _normalize_loras(params):
            if lora.get('id'):
                loras[lora['id']] = lora.get('scale', 1.0)
    return {
        'models': sorted(models) if models else ([conn['model']] if conn.get('model') else []),
        'loras':  [{'id': k, 'scale': v} for k, v in sorted(loras.items())],
    }


def load_style_presets():
    """Named negative-prompt/sampling presets for the image-mode tag editor.
    Edit style_presets.json to add more — no code change needed."""
    try:
        with open(STYLE_PRESETS_PATH) as f:
            return json.load(f)
    except Exception as e:
        print(f"Error loading style presets: {e}")
        return []


def _coerce_int(val, default):
    try:
        s = str(val).strip()
        if s == '' or s.lower() == 'none':
            return default
        return int(float(s))
    except (TypeError, ValueError):
        return default


def _coerce_float(val, default):
    try:
        s = str(val).strip()
        if s == '' or s.lower() == 'none':
            return default
        return float(s)
    except (TypeError, ValueError):
        return default


ASPECT_RATIO_PRESETS = [
    {'key': 'square',         'label': 'Square 1:1',       'width': 512,  'height': 512},
    {'key': 'portrait',       'label': 'Portrait 2:3',     'width': 512,  'height': 768},
    {'key': 'landscape',      'label': 'Landscape 3:2',    'width': 768,  'height': 512},
    {'key': 'portrait_tall',  'label': 'Portrait 9:16',    'width': 576,  'height': 1024},
    {'key': 'landscape_wide', 'label': 'Landscape 16:9',   'width': 1024, 'height': 576},
    {'key': 'wide_xl',        'label': 'Wide 16:9 (XL)',   'width': 1344, 'height': 768},
]


def get_aspect_ratio_presets():
    return ASPECT_RATIO_PRESETS


def _normalize_loras(params):
    """Normalize a tag's LoRA config to a list of {'id','scale'} dicts.
    Supports both the new stacked `loras` list and the older singular
    `lora`/`lora_scale` fields (still present in configs saved before
    multi-LoRA support was added)."""
    loras = params.get('loras')
    if isinstance(loras, list) and loras:
        out = []
        for l in loras:
            if not isinstance(l, dict):
                continue
            lid = (l.get('id') or '').strip()
            if lid:
                out.append({'id': lid, 'scale': _coerce_float(l.get('scale'), 1.0)})
        if out:
            return out
    legacy_id = (params.get('lora') or '').strip()
    if legacy_id:
        return [{'id': legacy_id, 'scale': _coerce_float(params.get('lora_scale'), 1.0)}]
    return []


def call_image_generation(prompt, params):
    """Generate image(s) via the SD server for one rendered prompt.

    params keys (all optional except model): model, negative_prompt, width,
    height, steps, guidance, seed, num_images, hf_token, loras (list of
    {id, scale}), scheduler.

    Returns (image_bytes_list, meta, usage_dict). usage keys mirror the LLM
    path (prompt_tokens/completion_tokens are 0 for images) so record_stat is
    reused unchanged. On failure image_bytes_list is empty and meta['error']
    is set.
    """
    conn  = get_active_image_connection()
    model = (params.get('model') or conn.get('model') or '').strip()

    request_count = cache.get(IMAGE_CACHE_KEYS["requests"], 0) + 1
    cache.set(IMAGE_CACHE_KEYS["requests"], request_count, None)

    payload = {
        'model_id':        model,
        'prompt':          prompt,
        'negative_prompt': params.get('negative_prompt', '') or '',
        'width':           _coerce_int(params.get('width'), 512),
        'height':          _coerce_int(params.get('height'), 512),
        'steps':           _coerce_int(params.get('steps'), 30),
        'guidance_scale':  _coerce_float(params.get('guidance'), 7.5),
        'seed':            _coerce_int(params.get('seed'), -1),
        'num_images':      max(1, _coerce_int(params.get('num_images'), 1)),
        'hf_token':        params.get('hf_token') or None,
        'loras':           _normalize_loras(params),
        'scheduler':       (params.get('scheduler') or 'default').strip() or 'default',
    }

    start = time.time()
    usage = {
        'prompt_tokens': 0, 'completion_tokens': 0, 'elapsed_sec': 0,
        'host': conn['host'], 'port': conn['port'], 'model': model,
    }
    try:
        data = _sd_request('/generate', payload, method='POST', timeout=SD_TIMEOUT)
        elapsed = time.time() - start
        usage['elapsed_sec'] = elapsed
        cache.set(IMAGE_CACHE_KEYS["total_time"],
                  cache.get(IMAGE_CACHE_KEYS["total_time"], 0.0) + elapsed, None)
        images = [base64.b64decode(b) for b in data.get('images', [])]
        meta = {'seed_used': data.get('seed_used'),
                'server_elapsed': data.get('elapsed_sec')}
        return images, meta, usage
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode('utf-8')).get('detail', str(e))
        except Exception:
            detail = str(e)
        usage['elapsed_sec'] = time.time() - start
        print(f"Image generation HTTP error: {detail}")
        return [], {'error': detail}, usage
    except Exception as e:
        usage['elapsed_sec'] = time.time() - start
        print(f"Image generation error: {e}")
        return [], {'error': str(e)}, usage


def estimate_image_generation(prompt, params):
    """Run ONE real generation with the given params to measure actual
    per-image time on the active hardware/model (extrapolating to a full
    project is the caller's job — this just produces a true sample).

    Returns (elapsed_sec, sample_image_url, error). elapsed_sec/url are None
    on failure, with `error` set.
    """
    images, meta, usage = call_image_generation(prompt, params)
    if not images:
        return None, None, meta.get('error', 'unknown error')

    scratch_dir = os.path.join(settings.MEDIA_ROOT, '_estimates')
    os.makedirs(scratch_dir, exist_ok=True)
    fname = f"estimate_{int(time.time() * 1000)}.png"
    with open(os.path.join(scratch_dir, fname), 'wb') as fh:
        fh.write(images[0])
    return usage['elapsed_sec'], settings.MEDIA_URL + '_estimates/' + fname, None


def _safe_col_name(out_col):
    return re.sub(r'[^A-Za-z0-9_-]+', '_', str(out_col)).strip('_') or 'img'


def _safe_filename_value(value, fallback):
    """Sanitize a cell value for use as (part of) a filename, falling back
    to `fallback` (typically 'row{N}') when the value is blank/NaN or
    sanitizes away to nothing."""
    if value is None:
        return fallback
    s = str(value).strip()
    if not s or s.lower() == 'nan':
        return fallback
    s = re.sub(r'[^A-Za-z0-9_-]+', '_', s).strip('_')
    return s[:80] or fallback


def _convert_image_bytes(png_bytes, ext):
    """The SD server always returns PNG bytes; convert to JPEG here if the
    project's chosen output format asks for it. JPEG has no alpha channel,
    so transparency is flattened onto white first."""
    if ext not in ('jpg', 'jpeg'):
        return png_bytes
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(png_bytes))
    if img.mode in ('RGBA', 'LA', 'P'):
        img = img.convert('RGBA')
        bg = Image.new('RGB', img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert('RGB')
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=92)
    return buf.getvalue()


def _image_base_name(row_data, naming_column, row_index):
    """User-facing base filename for a row's generated image(s) — the
    naming column's value when configured and present, else 'row{N}'."""
    if naming_column and row_data and naming_column in row_data:
        return _safe_filename_value(row_data.get(naming_column), f"row{row_index}")
    return f"row{row_index}"


def images_dir_for_tagged_path(tagged_path):
    """Derive the sibling `<name>_images/` folder + its MEDIA_ROOT-relative
    path from a `<name>_tagged.csv` path."""
    base = tagged_path[:-len('_tagged.csv')] if tagged_path.endswith('_tagged.csv') else os.path.splitext(tagged_path)[0]
    images_dir = base + '_images'
    images_rel = os.path.relpath(images_dir, settings.MEDIA_ROOT).replace(os.sep, '/')
    return images_dir, images_rel


# ─── Image manifest (attempt tracking + candidate lookup) ───────────────────
# A JSON sidecar next to the tagged CSV recording every image ever generated
# for a given (row, output column), independent of what the file is actually
# named on disk. This lets filenames stay clean (e.g. "SKU123.jpg" instead of
# "row0_image_a0_0.png") while still supporting retries/candidates: the
# manifest — not filename parsing — is the source of truth for attempt
# numbers and the Results-page grid picker.

_manifest_lock = threading.Lock()


def _manifest_path_for_tagged(tagged_path):
    base = tagged_path[:-len('_tagged.csv')] if tagged_path.endswith('_tagged.csv') else os.path.splitext(tagged_path)[0]
    return base + '_image_manifest.json'


def _load_manifest(tagged_path):
    try:
        with open(_manifest_path_for_tagged(tagged_path)) as f:
            return json.load(f)
    except Exception:
        return {}


def _next_attempt_index(tagged_path, row_index, out_col):
    """Each generation (initial run or retry) for a row/tag gets its own
    'attempt' number so retries add new candidate images instead of
    overwriting earlier ones — that's what makes the grid picker and
    regenerate-history work."""
    entries = _load_manifest(tagged_path).get(f"{row_index}:{out_col}", [])
    return (max((e['attempt'] for e in entries), default=-1) + 1)


def _save_generated_images(images_dir, images_rel, tagged_path, row_index, out_col,
                           attempt, images, base_name, ext):
    """Write generated image bytes to disk with a human-readable filename and
    record each one in the manifest. `base_name` should already be sanitized
    (see _image_base_name); a per-file existence check disambiguates the rare
    case where two rows sanitize to the same base name, so nothing on disk is
    ever silently overwritten."""
    saved_rel = []
    with _manifest_lock:
        manifest = _load_manifest(tagged_path)
        key = f"{row_index}:{out_col}"
        entries = manifest.setdefault(key, [])
        for n, img_bytes in enumerate(images):
            suffix = (f"_a{attempt}" if attempt > 0 else "") + (f"_{n}" if n > 0 else "")
            fname = f"{base_name}{suffix}.{ext}"
            path = os.path.join(images_dir, fname)
            if os.path.exists(path):
                fname = f"{base_name}_row{row_index}{suffix}.{ext}"
                path = os.path.join(images_dir, fname)
            with open(path, 'wb') as fh:
                fh.write(_convert_image_bytes(img_bytes, ext))
            rel = f"{images_rel}/{fname}"
            saved_rel.append(rel)
            entries.append({'rel_path': rel, 'attempt': attempt, 'n': n})
        with open(_manifest_path_for_tagged(tagged_path), 'w') as f:
            json.dump(manifest, f)
    return saved_rel


def list_image_candidates(tagged_path, row_index, out_col):
    """Every previously generated candidate image for one row/tag — the
    initial generation plus any retries — for the Results-page grid picker.
    Newest attempt first."""
    entries = _load_manifest(tagged_path).get(f"{row_index}:{out_col}", [])
    candidates = [{
        'rel_path': e['rel_path'],
        'url':      settings.MEDIA_URL + e['rel_path'],
        'attempt':  e['attempt'],
        'n':        e.get('n', 0),
    } for e in entries]
    candidates.sort(key=lambda c: (-c['attempt'], c['n']))
    return candidates


def select_image_candidate(tagged_path, row_index, out_col, rel_path):
    """Point a tagged-CSV image cell at a different already-generated candidate."""
    df = read_csv_safe(tagged_path, keep_default_na=False, dtype=str)
    if row_index < 0 or row_index >= len(df) or out_col not in df.columns:
        raise ValueError("Invalid row index or column.")
    df.at[row_index, out_col] = rel_path
    df.to_csv(tagged_path, index=False)


# ─── Review state (approve/reject) ──────────────────────────────────────────
# A lightweight sidecar JSON next to the tagged CSV — keeps the approve/reject
# mark out of the CSV itself so it doesn't interfere with downstream consumers
# of the tagged data.

_review_lock = threading.Lock()


def _review_path_for_tagged(tagged_path):
    base = tagged_path[:-len('_tagged.csv')] if tagged_path.endswith('_tagged.csv') else os.path.splitext(tagged_path)[0]
    return base + '_review.json'


def load_review_state(tagged_path):
    """{'<row_index>:<column>': 'approved'|'rejected'}"""
    try:
        with open(_review_path_for_tagged(tagged_path)) as f:
            return json.load(f)
    except Exception:
        return {}


def set_review_state(tagged_path, row_index, column, status):
    """status: 'approved' | 'rejected' | '' (clears the mark)."""
    key = f"{row_index}:{column}"
    with _review_lock:
        state = load_review_state(tagged_path)
        if status:
            state[key] = status
        else:
            state.pop(key, None)
        with open(_review_path_for_tagged(tagged_path), 'w') as f:
            json.dump(state, f)
    return state


# ─── Seed history (locked-seed retry) ───────────────────────────────────────
# {'<rel_path>': seed} sidecar next to the tagged CSV. Every generated image
# is recorded here, so a later "retry with the same seed" can look up the
# seed behind whichever candidate is currently shown in a cell (including one
# picked via the grid, not just the latest attempt) and reuse it — letting
# you tweak the prompt/negative-prompt/LoRA and see the effect on the same
# composition instead of a fresh random one.

_seeds_lock = threading.Lock()


def _seeds_path_for_tagged(tagged_path):
    base = tagged_path[:-len('_tagged.csv')] if tagged_path.endswith('_tagged.csv') else os.path.splitext(tagged_path)[0]
    return base + '_seeds.json'


def load_seed_state(tagged_path):
    try:
        with open(_seeds_path_for_tagged(tagged_path)) as f:
            return json.load(f)
    except Exception:
        return {}


def record_seeds(tagged_path, rel_paths, seed):
    if seed is None or not rel_paths:
        return
    with _seeds_lock:
        state = load_seed_state(tagged_path)
        for rel in rel_paths:
            state[rel] = seed
        with open(_seeds_path_for_tagged(tagged_path), 'w') as f:
            json.dump(state, f)


def get_seed_for_path(tagged_path, rel_path):
    if not rel_path:
        return None
    return load_seed_state(tagged_path).get(str(rel_path))


# ─── Bulk retry ──────────────────────────────────────────────────────────────
# Mirrors the PROGRESS_STATUS pattern used by row_by_row_tagger: a background
# daemon thread writes into a module-level dict keyed by job id, polled over
# HTTP from the Results page.

BULK_RETRY_STATUS = {}  # job_key -> dict(status, done, total, fixed, failed, message)
_bulk_retry_lock = threading.Lock()


def _run_bulk_retry(job_key, groups, lock_seed=False):
    """Shared retry loop for both 'retry all failed' (one project, error
    cells only) and the gallery's 'retry selected' (any cells, possibly
    spanning several projects) — one at a time, since the SD server
    serializes generation on its end anyway so there's no benefit to
    parallelizing here.

    groups: [{'tagged_path', 'config_data', 'images_dir', 'images_rel',
    'session_key', 'project_id', 'targets': [(row_index, col), ...]}, ...]
    """
    total = sum(len(g['targets']) for g in groups)
    with _bulk_retry_lock:
        BULK_RETRY_STATUS[job_key] = {
            'status': 'running', 'done': 0, 'total': total,
            'fixed': 0, 'failed': 0, 'message': '',
        }

    for g in groups:
        for row_index, col in g['targets']:
            try:
                regenerate_image_cell(
                    g['tagged_path'], g['config_data'], row_index, col,
                    g['images_dir'], g['images_rel'],
                    session_key=g.get('session_key'), project_id=g.get('project_id'),
                    lock_seed=lock_seed,
                )
                with _bulk_retry_lock:
                    BULK_RETRY_STATUS[job_key]['fixed'] += 1
            except Exception as e:
                with _bulk_retry_lock:
                    BULK_RETRY_STATUS[job_key]['failed'] += 1
                    BULK_RETRY_STATUS[job_key]['message'] = str(e)
            with _bulk_retry_lock:
                BULK_RETRY_STATUS[job_key]['done'] += 1

    with _bulk_retry_lock:
        BULK_RETRY_STATUS[job_key]['status'] = 'finished'


def bulk_retry_errors(job_key, tagged_path, config_data, images_dir, images_rel,
                      session_key=None, project_id=None):
    """Find every image cell currently holding an 'ERROR: ...' value and
    retry it (fresh seed, same settings)."""
    image_cols = {d['OutputColumn'] for d in config_data if (d.get('ImageParams') or '').strip()}
    df = read_csv_safe(tagged_path, keep_default_na=False)
    targets = [
        (int(row_index), col)
        for row_index, row in df.iterrows()
        for col in image_cols
        if col in df.columns and str(row[col]).startswith('ERROR:')
    ]
    _run_bulk_retry(job_key, [{
        'tagged_path': tagged_path, 'config_data': config_data,
        'images_dir': images_dir, 'images_rel': images_rel,
        'session_key': session_key, 'project_id': project_id,
        'targets': targets,
    }])


def bulk_retry_selected(job_key, groups, lock_seed=False):
    """Retry an explicit list of (row_index, column) cells, grouped by
    project — the Gallery's multi-select retry (as opposed to
    bulk_retry_errors, which scans one project for ERROR cells)."""
    _run_bulk_retry(job_key, groups, lock_seed=lock_seed)


# ─── Gallery (cross-project + per-project image browsing) ──────────────────
# Unlike the Results page, the Gallery has no single Django session to lean
# on — the cross-project view spans every image-mode project at once, and a
# per-project link from Home shouldn't disturb whatever session/project the
# user currently has open. Everything here is resolved straight from a
# `projects.csv` row instead.

def tagged_path_for_project(project):
    csv_path = project.get('csv_path', '') or ''
    if not csv_path:
        return ''
    base, _ext = os.path.splitext(csv_path)
    return base + '_tagged.csv'


def build_gallery_items(project):
    """Every generated-image cell for one project, flattened into gallery
    cards. Returns (items, tagged_path, images_dir, images_rel); the latter
    three are '' / None / '' when the project has no tagged output yet."""
    tagged_path = tagged_path_for_project(project)
    if not tagged_path or not os.path.exists(tagged_path):
        return [], '', None, ''

    config_data = load_config_file(project.get('config_path', ''))
    image_cols = [d['OutputColumn'] for d in config_data if (d.get('ImageParams') or '').strip()]
    if not image_cols:
        return [], tagged_path, None, ''

    images_dir, images_rel = images_dir_for_tagged_path(tagged_path)
    df = read_csv_safe(tagged_path, keep_default_na=False)
    review_state = load_review_state(tagged_path)
    naming_column = project.get('image_naming_column', '') or ''
    image_exts = ('.png', '.jpg', '.jpeg', '.webp')

    items = []
    for row_index, row in df.iterrows():
        for col in image_cols:
            if col not in df.columns:
                continue
            cell = row[col]
            sval = '' if (isinstance(cell, float) and pd.isna(cell)) else str(cell)
            if not sval:
                continue
            is_err = sval.startswith('ERROR:')
            is_img = sval.lower().endswith(image_exts)
            if not (is_err or is_img):
                continue

            label = ''
            if naming_column and naming_column in df.columns:
                nv = row[naming_column]
                label = '' if (isinstance(nv, float) and pd.isna(nv)) else str(nv)
            if not label:
                label = f"row{row_index}"

            items.append({
                'project_id':      project['project_id'],
                'project_name':    project.get('name', ''),
                'row_index':       int(row_index),
                'column':          col,
                'value':           sval,
                'is_image':        is_img,
                'is_error':        is_err,
                'url':             (settings.MEDIA_URL + sval) if is_img else '',
                'candidates_json': json.dumps(list_image_candidates(tagged_path, row_index, col)),
                'review':          review_state.get(f"{row_index}:{col}", '') if is_img else '',
                'label':           label,
            })
    return items, tagged_path, images_dir, images_rel


def build_gallery_zip(entries, include_csv=True):
    """entries: [(project, rel_paths_or_None), ...] — rel_paths_or_None is a
    list of MEDIA_ROOT-relative image paths to zip, or None for every file
    under that project's `<name>_images/` folder. Images are namespaced per
    project when more than one project is included. Returns raw zip bytes."""
    import io
    import zipfile

    buf = io.BytesIO()
    multi = len(entries) > 1
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for project, rel_paths in entries:
            tagged_path = tagged_path_for_project(project)
            if not tagged_path:
                continue
            images_dir, images_rel = images_dir_for_tagged_path(tagged_path)
            prefix = f"{_safe_col_name(project.get('name') or project['project_id'])}/" if multi else ''

            if rel_paths is None:
                if os.path.isdir(images_dir):
                    for fname in sorted(os.listdir(images_dir)):
                        fpath = os.path.join(images_dir, fname)
                        if os.path.isfile(fpath):
                            zf.write(fpath, f"{prefix}images/{fname}")
            else:
                media_root = os.path.normpath(settings.MEDIA_ROOT)
                for rel in rel_paths:
                    rel = str(rel).replace('\\', '/').lstrip('/')
                    # Only ever pull files out of *this* project's own images
                    # folder — rel paths arrive from the client (POST body),
                    # so this stops a crafted path from reaching outside it.
                    if not (rel == images_rel or rel.startswith(images_rel + '/')):
                        continue
                    fpath = os.path.normpath(os.path.join(settings.MEDIA_ROOT, rel))
                    if not fpath.startswith(media_root) or not os.path.isfile(fpath):
                        continue
                    zf.write(fpath, f"{prefix}images/{os.path.basename(rel)}")

            if include_csv and os.path.isfile(tagged_path):
                zf.write(tagged_path, f"{prefix}tagged.csv")

    return buf.getvalue()


# ─── Compare models ──────────────────────────────────────────────────────────

def compare_models_generate(prompt, params, model_ids):
    """Generate one image per model for the same prompt/params — powers the
    Compare Models page. Images are written to a scratch media folder (not
    tied to any project) since this is exploratory, not part of a tagging run.

    Returns a list of {model, image_url, elapsed_sec, seed_used, error}.
    """
    scratch_dir = os.path.join(settings.MEDIA_ROOT, '_compare')
    os.makedirs(scratch_dir, exist_ok=True)

    results = []
    for model_id in model_ids:
        images, meta, usage = call_image_generation(prompt, {**params, 'model': model_id})
        if not images:
            results.append({'model': model_id, 'image_url': None, 'elapsed_sec': None,
                            'seed_used': None, 'error': meta.get('error', 'unknown error')})
            continue
        fname = f"compare_{int(time.time() * 1000)}_{_safe_col_name(model_id)}.png"
        with open(os.path.join(scratch_dir, fname), 'wb') as fh:
            fh.write(images[0])
        results.append({
            'model':      model_id,
            'image_url':  settings.MEDIA_URL + '_compare/' + fname,
            'elapsed_sec': round(usage['elapsed_sec'], 2),
            'seed_used':  meta.get('seed_used'),
            'error':      None,
        })
    return results


def render_tag_prompt(definition, full_context, all_context):
    """Render one tag's PromptTemplate given the row's context.

    full_context: globally-selected columns (+ generated so far).
    all_context: every column (+ generated so far) — per-tag InputColumns can
    reach any of these even if not globally selected.

    Shared by the main tagging loop, single-row retry, and the cost/time
    estimator so all three render a prompt identically.
    """
    prompt_template = definition['PromptTemplate']
    tag_input_str = definition.get('InputColumns', '').strip()
    if tag_input_str == NO_CONTEXT_COLUMNS:
        # Explicitly "None" via the UI's chip picker — distinct from '' (unset,
        # falls through to full_context below): the user deliberately chose
        # zero context columns, so give the LLM none rather than everything.
        display_context = {}
    elif tag_input_str:
        tag_cols = {c.strip() for c in tag_input_str.split(',') if c.strip()}
        display_context = {k: v for k, v in all_context.items() if k in tag_cols}
        if not display_context:
            display_context = full_context
    else:
        display_context = full_context

    rendered_prompt = prompt_template
    for col, val in display_context.items():
        rendered_prompt = rendered_prompt.replace(f'{{{col}}}', str(val))
    return rendered_prompt, display_context


def regenerate_image_cell(tagged_path, config_data, row_index, out_col, images_dir, images_rel,
                          session_key=None, project_id=None, param_overrides=None, lock_seed=False):
    """Re-run image generation for one row/tag ('Retry') using the row's
    current (already-tagged) values as context.

    By default uses a fresh random seed. If lock_seed=True (and no explicit
    seed override), reuses the seed recorded for whichever candidate is
    currently shown in this cell — so you can tweak the prompt/negative
    prompt/LoRA/etc. in Define Columns and see the effect on the same
    composition instead of a new random one. Returns (new_relative_paths, seed_used).
    """
    definition = next((d for d in config_data if d['OutputColumn'] == out_col), None)
    if not definition:
        raise ValueError(f"No such output column: {out_col}")

    df = read_csv_safe(tagged_path, keep_default_na=False, dtype=str)
    if row_index < 0 or row_index >= len(df):
        raise ValueError(f"Row {row_index} out of range.")
    row_context = {c: df.loc[row_index, c] for c in df.columns}  # already holds final generated state
    rendered_prompt, _ = render_tag_prompt(definition, row_context, row_context)

    try:
        params = json.loads(definition.get('ImageParams') or '{}')
        if not isinstance(params, dict):
            params = {}
    except (ValueError, TypeError):
        params = {}
    params = {**params, **(param_overrides or {})}
    if param_overrides and 'seed' in param_overrides:
        pass  # explicit caller override wins
    elif lock_seed:
        locked_seed = get_seed_for_path(tagged_path, row_context.get(out_col))
        params['seed'] = locked_seed if locked_seed is not None else -1
    else:
        params['seed'] = -1  # fresh randomness on a plain retry

    images, meta, usage = call_image_generation(rendered_prompt, params)
    record_stat(
        usage['host'], usage['port'], usage['model'],
        session_key, project_id,
        usage['prompt_tokens'], usage['completion_tokens'], usage['elapsed_sec'],
    )
    if not images:
        raise RuntimeError(meta.get('error', 'unknown error'))

    naming_column, image_format = _project_image_settings(project_id)
    base_name = _image_base_name(row_context, naming_column, row_index)
    attempt   = _next_attempt_index(tagged_path, row_index, out_col)
    saved_rel = _save_generated_images(images_dir, images_rel, tagged_path, row_index, out_col,
                                       attempt, images, base_name, image_format)
    record_seeds(tagged_path, saved_rel, meta.get('seed_used'))

    df.at[row_index, out_col] = saved_rel[0]
    df.to_csv(tagged_path, index=False)
    return saved_rel, meta.get('seed_used')


def _generate_image_for_tag(definition, rendered_prompt, images_dir, images_rel,
                            row_index, out_col, session_key, project_id, tagged_path,
                            row_data=None, naming_column='', image_format='png'):
    """Run one image generation for a tag, save the image(s), record a stat.

    Returns (cell_value, explanation, image_url, all_relative_paths, gen_meta):
    cell_value is the MEDIA_ROOT-relative path of the first image written
    into the tagged CSV (or an "ERROR: …" string on failure); image_url is
    that path prefixed with MEDIA_URL for the live-log thumbnail ('' on
    failure); all_relative_paths lists every image from this call (for
    num_images > 1 / the grid picker); gen_meta carries the generation
    parameters/timing for the live-log detail line ('error' key set on
    failure instead).
    """
    try:
        params = json.loads(definition.get('ImageParams') or '{}')
        if not isinstance(params, dict):
            params = {}
    except (ValueError, TypeError):
        params = {}

    attempt_params = params
    for attempt in range(1, IMAGE_GEN_MAX_ATTEMPTS + 1):
        images, meta, usage = call_image_generation(rendered_prompt, attempt_params)
        record_stat(
            usage['host'], usage['port'], usage['model'],
            session_key, project_id,
            usage['prompt_tokens'], usage['completion_tokens'], usage['elapsed_sec'],
        )
        if images:
            break
        err = meta.get('error', 'unknown error')
        if attempt < IMAGE_GEN_MAX_ATTEMPTS and _is_transient_image_error(err):
            print(f"Image generation attempt {attempt}/{IMAGE_GEN_MAX_ATTEMPTS} failed "
                  f"transiently ({err}); retrying with a fresh seed...")
            # Force a fresh seed on retry — an explicit locked seed would
            # otherwise reproduce the exact same (possibly blank) decode.
            attempt_params = {**params, 'seed': -1}
            time.sleep(IMAGE_GEN_RETRY_DELAY_SEC)
            continue
        break

    model = params.get('model') or usage.get('model', '')

    if not images:
        err = meta.get('error', 'unknown error')
        gen_meta = {'model': model, 'elapsed_sec': usage.get('elapsed_sec'), 'error': err}
        return f"ERROR: {err}", f"Image generation failed: {err}", '', [], gen_meta

    base_name = _image_base_name(row_data, naming_column, row_index)
    attempt   = _next_attempt_index(tagged_path, row_index, out_col)
    saved_rel = _save_generated_images(images_dir, images_rel, tagged_path, row_index, out_col,
                                       attempt, images, base_name, image_format)
    record_seeds(tagged_path, saved_rel, meta.get('seed_used'))

    cell_value = saved_rel[0]
    image_url  = settings.MEDIA_URL + saved_rel[0]
    seed  = meta.get('seed_used')
    explanation = f"Generated with {model}" + (f" (seed {seed})" if seed is not None else "")
    gen_meta = {
        'model':        model,
        'loras':        _normalize_loras(params),
        'seed':         seed,
        'width':        _coerce_int(params.get('width'), 512),
        'height':       _coerce_int(params.get('height'), 512),
        'steps':        _coerce_int(params.get('steps'), 30),
        'guidance':     _coerce_float(params.get('guidance'), 7.5),
        'scheduler':    (params.get('scheduler') or 'default').strip() or 'default',
        'num_images':   len(saved_rel),
        'attempt':      attempt,
        'elapsed_sec':  usage.get('elapsed_sec'),
    }
    return cell_value, explanation, image_url, saved_rel, gen_meta


# ─── Projects ────────────────────────────────────────────────────────────────

def load_projects():
    path = os.path.normpath(PROJECTS_CSV)
    if not os.path.exists(path):
        return []
    try:
        # T01 review round 2: the input_columns registry column is read as a
        # string — with pandas' default inference a saved name like '2020'
        # became the float 2020.0 ('2020.0' as a string) whenever another
        # project's row was empty, matching no column.
        df = pd.read_csv(path, dtype={'input_columns': str})
        if not {'project_id', 'name', 'status'}.issubset(df.columns):
            return []
        for col in ('total_rows', 'done_rows'):
            if col in df.columns:
                df[col] = df[col].fillna(0).astype(int)
        for col in ('csv_path', 'config_path', 'session_key', 'status'):
            if col in df.columns:
                df[col] = df[col].fillna('').astype(str)
        # Project mode: 'text' (LLM tagging) or 'image' (Stable Diffusion).
        # Older registries have no column — default them to 'text'.
        if 'mode' in df.columns:
            df['mode'] = df['mode'].fillna('text').replace('', 'text').astype(str)
        else:
            df['mode'] = 'text'
        # Per-project image settings — older registries predate these columns.
        if 'image_naming_column' in df.columns:
            df['image_naming_column'] = df['image_naming_column'].fillna('').astype(str)
        else:
            df['image_naming_column'] = ''
        if 'image_format' in df.columns:
            df['image_format'] = df['image_format'].fillna('png').replace('', 'png').astype(str)
        else:
            df['image_format'] = 'png'
        # T01 review finding 4: the global input columns the run uses as row
        # context, saved with the project by define_columns_view (the browser
        # session alone is not authoritative — project_open_view does not
        # restore it). Older registries predate the column: default '' there;
        # the views fall back to the session and refuse when both are unknown.
        if 'input_columns' in df.columns:
            df['input_columns'] = df['input_columns'].fillna('').astype(str)
        else:
            df['input_columns'] = ''
        return df.sort_values('last_updated', ascending=False).to_dict('records')
    except Exception as e:
        print(f"Error loading projects: {e}")
        return []


def get_project(project_id):
    return next((p for p in load_projects() if str(p['project_id']) == str(project_id)), None)


def save_project(project_id, name, csv_path, config_path='', mode='text'):
    path = os.path.normpath(PROJECTS_CSV)
    with _projects_lock:
        projects = load_projects()
        now = datetime.now().isoformat()
        existing = next((p for p in projects if str(p['project_id']) == str(project_id)), None)
        if not existing:
            projects.insert(0, {
                'project_id': project_id,
                'name': name,
                'csv_path': csv_path,
                'config_path': config_path or '',
                'created_at': now,
                'last_updated': now,
                'status': 'idle',
                'total_rows': 0,
                'done_rows': 0,
                'session_key': '',
                'mode': mode or 'text',
                'image_naming_column': '',
                'image_format': 'png',
                'input_columns': '',
            })
        else:
            existing['last_updated'] = now
            existing['config_path'] = config_path or existing.get('config_path', '')
            existing['mode'] = mode or existing.get('mode', 'text')
        pd.DataFrame(projects).to_csv(path, index=False)


def update_project(project_id, **kwargs):
    path = os.path.normpath(PROJECTS_CSV)
    with _projects_lock:
        projects = load_projects()
        for p in projects:
            if str(p['project_id']) == str(project_id):
                p.update(kwargs)
                p['last_updated'] = datetime.now().isoformat()
                break
        pd.DataFrame(projects).to_csv(path, index=False)


def delete_project(project_id):
    path = os.path.normpath(PROJECTS_CSV)
    with _projects_lock:
        projects = load_projects()
        target = next((p for p in projects if str(p['project_id']) == str(project_id)), None)
        projects = [p for p in projects if str(p['project_id']) != str(project_id)]
        pd.DataFrame(projects).to_csv(path, index=False)

    # A running/paused tagging thread for this project may still be alive
    # (e.g. the user paused it, then deleted the project without stopping
    # it first). Signal it to stop and unblock the pause wait-loop so it
    # exits on its own instead of looping forever against files we're
    # about to delete.
    session_key = target.get('session_key') if target else None
    if session_key and session_key in PROGRESS_STATUS:
        CANCEL_FLAGS[session_key] = True
        PAUSE_FLAGS[session_key] = False

    # Projects created after the per-project-folder change store all their
    # files under media/<project_id>/ — safe to remove outright. Older
    # projects still point at flat media/<name>... paths shared by naming
    # convention only, so leave those files on disk (metadata-only delete).
    if target and target.get('csv_path'):
        project_dir = os.path.dirname(os.path.abspath(target['csv_path']))
        if os.path.basename(project_dir) == str(project_id):
            shutil.rmtree(project_dir, ignore_errors=True)

    remove_rag_project(project_id)


def create_image_test_run_project(csv_path, config_path, base_name,
                                  image_naming_column='', image_format='png', sample_size=5):
    """Duplicate the current image project into a throwaway project containing
    only `sample_size` random rows from the full uploaded file.

    Image generation is the slowest and flakiest step in a run, so smoke-
    testing the current tag config against a handful of rows (seconds, not
    the full batch) before committing to the whole file is worth a one-click
    button. The duplicate is a project like any other — it shows up on the
    dashboard and can be deleted with the normal delete_project cleanup once
    the user is done with it.

    Returns (project_id, csv_path, config_path) for the new project.
    """
    df = read_csv_safe(csv_path, keep_default_na=False, dtype=str)
    n = min(sample_size, len(df))
    sample_df = df.sample(n=n).reset_index(drop=True) if n > 0 else df

    project_id  = str(uuid.uuid4())
    project_dir = os.path.join(settings.MEDIA_ROOT, project_id)
    os.makedirs(project_dir, exist_ok=True)

    new_csv_path = os.path.join(project_dir, os.path.basename(csv_path))
    sample_df.to_csv(new_csv_path, index=False)

    new_config_path = ''
    if config_path and os.path.exists(config_path):
        new_config_path = os.path.join(project_dir, os.path.basename(config_path))
        shutil.copyfile(config_path, new_config_path)

    save_project(
        project_id=project_id,
        name=f"{base_name} (test run)",
        csv_path=new_csv_path,
        config_path=new_config_path,
        mode='image',
    )
    if image_naming_column or image_format:
        update_project(project_id, image_naming_column=image_naming_column,
                       image_format=image_format or 'png')
    return project_id, new_csv_path, new_config_path


def _project_image_settings(project_id):
    """(naming_column, format) for a project's generated-image filenames.
    Falls back to row-index naming / PNG when unset or the project is
    missing (e.g. exploratory calls with no project_id)."""
    if not project_id:
        return '', 'png'
    proj = get_project(project_id)
    if not proj:
        return '', 'png'
    fmt = (proj.get('image_format') or 'png').lower()
    if fmt not in ('png', 'jpg', 'jpeg'):
        fmt = 'png'
    return proj.get('image_naming_column', '') or '', fmt


# ─── Stats ───────────────────────────────────────────────────────────────────

def record_stat(host, port, model, session_key, project_id,
                prompt_tokens, completion_tokens, elapsed_sec):
    path = os.path.normpath(STATS_CSV)
    row = pd.DataFrame([{
        'timestamp':        datetime.now().isoformat(),
        'host':             host,
        'port':             str(port),
        'model':            model,
        'session_key':      session_key or '',
        'project_id':       project_id or '',
        'prompt_tokens':    int(prompt_tokens),
        'completion_tokens': int(completion_tokens),
        'elapsed_sec':      round(float(elapsed_sec), 3),
    }])
    with _stats_lock:
        write_header = not os.path.exists(path)
        row.to_csv(path, mode='a', header=write_header, index=False)


def get_host_stats():
    """Return per-(host, port, model) aggregated stats."""
    path = os.path.normpath(STATS_CSV)
    if not os.path.exists(path):
        return []
    try:
        df = pd.read_csv(path)
        if df.empty:
            return []
        agg = df.groupby(['host', 'port', 'model'], as_index=False).agg(
            requests=('elapsed_sec', 'count'),
            total_sec=('elapsed_sec', 'sum'),
            prompt_tokens=('prompt_tokens', 'sum'),
            completion_tokens=('completion_tokens', 'sum'),
        )
        agg['total_sec'] = agg['total_sec'].round(1)
        return agg.sort_values('total_sec', ascending=False).to_dict('records')
    except Exception as e:
        print(f"Error loading stats: {e}")
        return []


# ─── LLM call ────────────────────────────────────────────────────────────────

# Thinking models write hundreds of hidden tokens before a one-word answer.
# Tagging calls ask for none; the variable changes the value, and an empty
# value sends nothing at all.
REASONING_EFFORT_ENV = 'ODT_LLM_REASONING_EFFORT'


def _create_tagging_completion(client, conn, **request):
    """chat.completions.create with reasoning_effort, for a server that takes
    it. One that answers 400 about reasoning or thinking is asked again
    without it, and `conn` remembers that for the rest of its run."""
    effort = os.environ.get(REASONING_EFFORT_ENV, 'none').strip()
    if effort and not conn.get('rejects_reasoning_effort'):
        try:
            return client.chat.completions.create(
                **request, extra_body={'reasoning_effort': effort})
        except openai.BadRequestError as e:
            message = str(e).lower()
            if 'reasoning' not in message and 'think' not in message:
                raise
            conn['rejects_reasoning_effort'] = True
    return client.chat.completions.create(**request)

def _short_failure_reason(err):
    """One-line, bounded version of an exception for the FAILED: note and the
    run status — a traceback or a wall of text has no place in a CSV cell."""
    reason = ' '.join(str(err).split())
    return reason[:200] + ('…' if len(reason) > 200 else '')


def call_llm_tagging(system_prompt, user_prompt, conn=None):
    """
    Returns (best_answer, explanation, usage_dict).
    usage_dict keys: prompt_tokens, completion_tokens, elapsed_sec, host, port, model.

    A failed call returns best_answer=None with the short failure reason in
    `explanation` — a failure is never a value. An empty reply from the model
    counts as a failure too. Callers must leave the cell empty on failure and
    must not record failed calls in the stats.

    `conn` is the connection of the run making the call; without one, the
    active connection.
    """
    conn = conn or get_active_connection()
    try:
        request_count = cache.get(LLM_CACHE_KEYS["requests"], 0) + 1
        cache.set(LLM_CACHE_KEYS["requests"], request_count, None)

        start_time = time.time()
        client, model_name = get_llm_client(conn)
        response = _create_tagging_completion(
            client, conn,
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ]
        )
        elapsed_time = time.time() - start_time

        total_time = cache.get(LLM_CACHE_KEYS["total_time"], 0.0) + elapsed_time
        cache.set(LLM_CACHE_KEYS["total_time"], total_time, None)

        message = (response.choices[0].message.content or '').strip()
        if "Best Answer:" in message and "Explanation:" in message:
            parts = message.split("Explanation:")
            best_answer = parts[0].replace("Best Answer:", "").strip()
            explanation = parts[1].strip()
        else:
            best_answer = message.strip()
            explanation = "No explanation provided."

        usage = getattr(response, 'usage', None)
        usage_dict = {
            'prompt_tokens':     getattr(usage, 'prompt_tokens',     0) if usage else 0,
            'completion_tokens': getattr(usage, 'completion_tokens', 0) if usage else 0,
            'elapsed_sec':       elapsed_time,
            'host':              conn['host'],
            'port':              conn['port'],
            'model':             conn['model'],
        }
        if not best_answer:
            # An empty reply is not an answer — signal failure so the cell
            # stays empty and a later retry can fill it.
            return None, "empty reply from model", usage_dict
        return best_answer, explanation, usage_dict

    except Exception as e:
        print(f"LLM API error: {e}")
        return None, _short_failure_reason(e), {
            'prompt_tokens': 0, 'completion_tokens': 0, 'elapsed_sec': 0,
            'host': conn['host'], 'port': conn['port'], 'model': conn['model'],
        }


# ─── Config file ─────────────────────────────────────────────────────────────

def load_config_file(config_path):
    if not config_path or not os.path.exists(config_path):
        return []
    try:
        # As written: a condition or default value of 'N/A' or 'None' is text.
        df = read_csv_safe(config_path, keep_default_na=False, dtype=str)
        if 'OutputColumn' not in df.columns or 'PromptTemplate' not in df.columns:
            return []
        records = df.to_dict('records')
        str_fields = ('ConditionField', 'ConditionOp', 'ConditionValue',
                      'DefaultValue', 'SendContext', 'InputColumns', 'ImageParams',
                      'NodeX', 'NodeY', 'RetrievalConfig')
        for r in records:
            r.setdefault('ConditionField', '')
            r.setdefault('ConditionOp',    '==')
            r.setdefault('ConditionValue', '')
            r.setdefault('DefaultValue',   '')
            r.setdefault('SendContext',    '')
            r.setdefault('InputColumns',   '')
            r.setdefault('ImageParams',    '')
            r.setdefault('NodeX',          '')
            r.setdefault('NodeY',          '')
            r.setdefault('RetrievalConfig', '')
            for k in str_fields:
                val = r[k]
                if not isinstance(val, str):
                    # pandas reads '0'/'1' as int; NaN as float — convert properly
                    try:
                        r[k] = '' if pd.isna(val) else str(val)
                    except (TypeError, ValueError):
                        r[k] = str(val)
        return records
    except Exception as e:
        print(f"Error reading config file: {e}")
        return []


def save_config_file(config_path, config_data):
    pd.DataFrame(config_data).to_csv(config_path, index=False)


def parse_retrieval_config(definition):
    """A tag's RetrievalConfig cell is a JSON blob, same precedent as
    ImageParams — {'enabled': bool, 'top_k': int}. query_columns isn't
    stored separately; retrieval always queries with whatever columns the
    tag itself already uses (its InputColumns / effective context)."""
    try:
        cfg = json.loads(definition.get('RetrievalConfig') or '{}')
        if not isinstance(cfg, dict):
            cfg = {}
    except (ValueError, TypeError):
        cfg = {}
    return {
        'enabled': bool(cfg.get('enabled')),
        'top_k':   max(1, _coerce_int(cfg.get('top_k'), 3)),
    }


# ─── Reference data (retrieval-augmented tagging) ───────────────────────────
# Grounds text-mode tags against bulk reference data (structured CSV and/or
# unstructured txt/md/PDF, any number of files) a project attaches — too
# large to fit in a prompt, so only the most relevant chunks are pulled in
# per row. No new server: embeddings go through the same Ollama connection
# already used for tagging (see embed_texts above), and the index is a flat
# file on disk next to the project's other output, not a hosted vector DB.
#
# Which projects use RAG, and which files/embedding model/index state each
# one has, is tracked in one maintained registry — rag_projects.json — kept
# separate from projects.csv (which stays mode-agnostic) the same way
# image-mode settings live inline on the project row but SD server state
# lives in image_connections.csv rather than being crammed in beside it.

REFERENCE_CHUNK_SIZE    = 800  # characters, for unstructured text/PDF chunking
REFERENCE_CHUNK_OVERLAP = 100

REFERENCE_INDEX_STATUS = {}  # project_id -> dict(status, done, total, message, start_time)
_reference_index_lock  = threading.Lock()
_reference_index_cache = {}  # project_id -> (vectors_mtime, vectors, meta)
_rag_registry_lock     = threading.Lock()


def _reference_index_dir(project_id):
    proj = get_project(project_id)
    if proj and proj.get('csv_path'):
        project_dir = os.path.dirname(os.path.abspath(proj['csv_path']))
    else:
        project_dir = os.path.join(settings.MEDIA_ROOT, str(project_id))
    return os.path.join(project_dir, 'reference_index')


def _reference_files_dir(project_id):
    proj = get_project(project_id)
    if proj and proj.get('csv_path'):
        project_dir = os.path.dirname(os.path.abspath(proj['csv_path']))
    else:
        project_dir = os.path.join(settings.MEDIA_ROOT, str(project_id))
    return os.path.join(project_dir, 'reference')


# ─── RAG project registry (rag_projects.json) ───────────────────────────────

def load_rag_registry():
    path = os.path.normpath(RAG_PROJECTS_JSON)
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_rag_registry(registry):
    path = os.path.normpath(RAG_PROJECTS_JSON)
    with open(path, 'w') as f:
        json.dump(registry, f, indent=2)


def get_rag_project_entry(project_id):
    return load_rag_registry().get(str(project_id))


def list_reference_files(project_id):
    entry = get_rag_project_entry(project_id)
    return entry.get('reference_files', []) if entry else []


def add_reference_file(project_id, filename, path, file_type, size_bytes):
    """Register one uploaded reference file against a project. Safe to call
    repeatedly — this is how a project accumulates as many reference files
    as the user wants, both at initial upload and later from Define Columns."""
    with _rag_registry_lock:
        registry = load_rag_registry()
        entry = registry.setdefault(str(project_id), {
            'reference_files': [], 'embedding_model': '', 'index_built_at': None,
            'total_chunks': 0, 'dims': 0,
        })
        entry['reference_files'].append({
            'filename':    filename,
            'path':        path,
            'type':        file_type,
            'size_bytes':  size_bytes,
            'added_at':    datetime.now().isoformat(),
            'chunk_count': None,  # filled in once an index is built
        })
        _save_rag_registry(registry)


def remove_reference_file(project_id, filename):
    """Unregister one reference file and delete it from disk. Returns True
    if a file was actually removed."""
    with _rag_registry_lock:
        registry = load_rag_registry()
        entry = registry.get(str(project_id))
        if not entry:
            return False
        before = len(entry['reference_files'])
        removed = [f for f in entry['reference_files'] if f['filename'] == filename]
        entry['reference_files'] = [f for f in entry['reference_files'] if f['filename'] != filename]
        if len(entry['reference_files']) == before:
            return False
        _save_rag_registry(registry)
    for f in removed:
        try:
            os.remove(f['path'])
        except OSError:
            pass
    # The old index no longer matches the current file set — safest to drop
    # it outright rather than leave a stale one that silently retrieves from
    # a file the user just removed.
    _clear_reference_index(project_id)
    return True


def remove_rag_project(project_id):
    with _rag_registry_lock:
        registry = load_rag_registry()
        if registry.pop(str(project_id), None) is not None:
            _save_rag_registry(registry)


def update_rag_index_meta(project_id, embedding_model, total_chunks, dims, per_file_chunk_counts):
    with _rag_registry_lock:
        registry = load_rag_registry()
        entry = registry.get(str(project_id))
        if not entry:
            return
        entry['embedding_model'] = embedding_model
        entry['index_built_at']  = datetime.now().isoformat()
        entry['total_chunks']    = total_chunks
        entry['dims']            = dims
        for f in entry['reference_files']:
            if f['filename'] in per_file_chunk_counts:
                f['chunk_count'] = per_file_chunk_counts[f['filename']]
        _save_rag_registry(registry)


def _clear_reference_index(project_id):
    index_dir = _reference_index_dir(project_id)
    shutil.rmtree(index_dir, ignore_errors=True)
    _reference_index_cache.pop(project_id, None)
    with _rag_registry_lock:
        registry = load_rag_registry()
        entry = registry.get(str(project_id))
        if entry:
            entry['index_built_at'] = None
            entry['total_chunks'] = 0
            entry['dims'] = 0
            for f in entry['reference_files']:
                f['chunk_count'] = None
            _save_rag_registry(registry)


# ─── Chunking (structured CSV / unstructured text / PDF) ───────────────────

def chunk_structured_csv(path):
    """One chunk per row, rendered as the same key:value text used to build
    the tagging prompt's context section — keeps a retrieved match readable
    rather than a wall of CSV. Original fields are kept alongside for a
    cleaner re-display if ever needed. `source` is prefixed with the
    filename so a match stays traceable once multiple files are combined
    into one index."""
    label = os.path.basename(path)
    df = read_csv_safe(path)
    chunks = []
    for i, row in df.iterrows():
        fields = {c: ('' if pd.isna(row[c]) else row[c]) for c in df.columns}
        text = "\n".join(f"{k}: {v}" for k, v in fields.items())
        chunks.append({'text': text, 'source': f'{label} — row {i}', 'file': label, 'fields': fields})
    return chunks


def _window_chunks(text, label, size=REFERENCE_CHUNK_SIZE, overlap=REFERENCE_CHUNK_OVERLAP, page_suffix=''):
    text = re.sub(r'\s+', ' ', text).strip()
    pieces = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        piece = text[start:end].strip()
        if piece:
            pieces.append(piece)
        if end == len(text):
            break
        start = end - overlap

    base = f'{label}{page_suffix}'
    chunks = []
    for idx, piece in enumerate(pieces):
        source = base if len(pieces) == 1 else f'{base} — chunk {idx + 1}/{len(pieces)}'
        chunks.append({'text': piece, 'source': source, 'file': label, 'fields': {}})
    return chunks


def chunk_unstructured_text(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        text = f.read()
    return _window_chunks(text, os.path.basename(path))


def extract_pdf_chunks(path):
    from pypdf import PdfReader
    label = os.path.basename(path)
    reader = PdfReader(path)
    if reader.is_encrypted:
        # Most "protected" PDFs (permissions-only, no real user password)
        # decrypt fine with an empty password — requires the `cryptography`
        # package for AES-encrypted ones (see requirements.txt). A PDF with
        # a real user password still fails here, surfaced as a normal
        # per-file error by the caller rather than crashing anything.
        reader.decrypt('')
    chunks = []
    for page_num, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ''
        chunks.extend(_window_chunks(text, label, page_suffix=f' p.{page_num}'))
    return chunks


def build_reference_chunks(reference_path):
    """Structured CSV -> one chunk per row; PDF -> per-page windowed text;
    anything else (txt/md) -> windowed text over the whole file. Every
    chunk carries a `file` key (the originating filename) so multi-file
    indexes can report per-file chunk counts and traceable sources."""
    ext = os.path.splitext(reference_path)[1].lower()
    if ext == '.csv':
        return chunk_structured_csv(reference_path)
    if ext == '.pdf':
        return extract_pdf_chunks(reference_path)
    return chunk_unstructured_text(reference_path)


def estimate_reference_chunk_count(project_id):
    """Cheap preview (pure text/CSV parsing, no network calls) of how many
    chunks Build Index will produce across every attached reference file —
    shown before the user commits to the (potentially slow) embedding job."""
    total = 0
    per_file = {}
    for f in list_reference_files(project_id):
        if not os.path.exists(f['path']):
            per_file[f['filename']] = None
            continue
        try:
            n = len(build_reference_chunks(f['path']))
        except Exception:
            n = None
        per_file[f['filename']] = n
        total += n or 0
    return total, per_file


REFERENCE_EMBED_BATCH = 16


def build_reference_index(project_id):
    """One-time (per project, per embedding model, per file set) job: chunk
    every reference file attached to the project, embed every chunk, and
    write vectors.npy + meta.jsonl + manifest.json under the project's
    reference_index/ folder — one combined index across all files. Progress
    (including a start_time for ETA) is tracked the same way bulk image
    retries are — a module-level dict polled over HTTP — since this can
    take a while for a large reference file.

    Never raises: this always runs in a bare `threading.Thread(target=...)`
    (see build_reference_index_view) with nothing to catch an escaped
    exception — one previously crashed the thread with no status ever
    recorded (an unreadable PDF failing before REFERENCE_INDEX_STATUS was
    even initialized), leaving the Build Index UI polling a plain 400
    forever. Every failure path — bad config, a missing/corrupt file, an
    embedding call failing partway through — is instead caught and
    recorded in REFERENCE_INDEX_STATUS, matching row_by_row_tagger's same
    convention for the same reason. Returns the manifest dict on success,
    None on failure."""
    with _reference_index_lock:
        REFERENCE_INDEX_STATUS[project_id] = {
            'status': 'running', 'done': 0, 'total': 0, 'message': '',
            'start_time': time.time(),
        }

    def fail(message):
        with _reference_index_lock:
            REFERENCE_INDEX_STATUS[project_id]['status']  = 'error'
            REFERENCE_INDEX_STATUS[project_id]['message'] = message

    try:
        files = list_reference_files(project_id)
        if not files:
            fail('This project has no reference files attached.')
            return None
        missing = [f['filename'] for f in files if not os.path.exists(f['path'])]
        if missing:
            fail(f"Reference file(s) missing on disk: {', '.join(missing)}")
            return None

        conn = get_active_connection()
        embedding_model = (conn.get('embedding_model') or '').strip()
        if not embedding_model:
            fail('Set an embedding model in the Connection Editor first.')
            return None

        chunks = []
        per_file_counts = {}
        for f in files:
            try:
                file_chunks = build_reference_chunks(f['path'])
            except Exception as e:
                raise RuntimeError(f"Could not read '{f['filename']}': {e}") from e
            per_file_counts[f['filename']] = len(file_chunks)
            chunks.extend(file_chunks)
        total = len(chunks)
        with _reference_index_lock:
            REFERENCE_INDEX_STATUS[project_id]['total'] = total

        if total == 0:
            fail('No text could be extracted from the reference file(s).')
            return None

        vectors = []
        for start in range(0, total, REFERENCE_EMBED_BATCH):
            batch = chunks[start:start + REFERENCE_EMBED_BATCH]
            vectors.extend(embed_texts([c['text'] for c in batch], embedding_model, conn=conn))
            with _reference_index_lock:
                REFERENCE_INDEX_STATUS[project_id]['done'] = min(start + REFERENCE_EMBED_BATCH, total)
    except Exception as e:
        fail(str(e))
        return None

    index_dir = _reference_index_dir(project_id)
    os.makedirs(index_dir, exist_ok=True)
    arr = np.array(vectors, dtype=np.float32)
    np.save(os.path.join(index_dir, 'vectors.npy'), arr)
    with open(os.path.join(index_dir, 'meta.jsonl'), 'w') as f:
        for i, c in enumerate(chunks):
            f.write(json.dumps({'chunk_id': i, 'text': c['text'], 'source': c['source'], 'file': c['file']}) + '\n')
    dims = int(arr.shape[1]) if arr.size else 0
    manifest = {
        'embedding_model': embedding_model,
        'dims':            dims,
        'chunk_count':     total,
        'files':           [{'filename': f['filename'], 'chunk_count': per_file_counts[f['filename']]} for f in files],
        'built_at':        datetime.now().isoformat(),
    }
    with open(os.path.join(index_dir, 'manifest.json'), 'w') as f:
        json.dump(manifest, f)

    update_rag_index_meta(project_id, embedding_model, total, dims, per_file_counts)

    _reference_index_cache.pop(project_id, None)
    with _reference_index_lock:
        REFERENCE_INDEX_STATUS[project_id]['status'] = 'finished'
    return manifest


def get_reference_manifest(project_id):
    manifest_path = os.path.join(_reference_index_dir(project_id), 'manifest.json')
    try:
        with open(manifest_path) as f:
            return json.load(f)
    except Exception:
        return None


def reference_index_is_stale(project_id):
    """True when the project has reference file(s) attached but no index
    yet, or the active connection's embedding model has changed since the
    index was built (the old vectors are no longer comparable to a
    freshly embedded query)."""
    if not list_reference_files(project_id):
        return False
    manifest = get_reference_manifest(project_id)
    if not manifest:
        return True
    active_embedding_model = (get_active_connection().get('embedding_model') or '').strip()
    return manifest.get('embedding_model') != active_embedding_model


def load_reference_index(project_id):
    index_dir    = _reference_index_dir(project_id)
    vectors_path = os.path.join(index_dir, 'vectors.npy')
    meta_path    = os.path.join(index_dir, 'meta.jsonl')
    if not (os.path.exists(vectors_path) and os.path.exists(meta_path)):
        return None, None

    mtime  = os.path.getmtime(vectors_path)
    cached = _reference_index_cache.get(project_id)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]

    vectors = np.load(vectors_path)
    meta = []
    with open(meta_path) as f:
        for line in f:
            line = line.strip()
            if line:
                meta.append(json.loads(line))
    _reference_index_cache[project_id] = (mtime, vectors, meta)
    return vectors, meta


def retrieve_reference_chunks(project_id, query_text, top_k=3, conn=None):
    """Embed `query_text` with the same model the index was built with, then
    return the top_k reference chunks by cosine similarity. Plain numpy
    brute-force — adequate at the scale this feature targets (thousands to
    tens of thousands of chunks); returns [] rather than raising whenever
    retrieval isn't usable (no index yet, empty query, embedding call
    failed), since a grounding step failing shouldn't break the tagging run."""
    if not query_text or not query_text.strip():
        return []
    vectors, meta = load_reference_index(project_id)
    if vectors is None or len(vectors) == 0:
        return []
    manifest = get_reference_manifest(project_id)
    embedding_model = (manifest or {}).get('embedding_model', '')
    if not embedding_model:
        return []
    try:
        embeds = embed_texts([query_text], embedding_model, conn=conn)
        if not embeds:
            return []
        query_vec = np.array(embeds[0], dtype=np.float32)
    except Exception as e:
        print(f"Retrieval embedding error: {e}")
        return []

    query_norm = np.linalg.norm(query_vec)
    if query_norm == 0:
        return []
    sims = (vectors @ query_vec) / (np.linalg.norm(vectors, axis=1) * query_norm + 1e-8)
    k = max(1, min(top_k, len(sims)))
    top_idx = np.argsort(-sims)[:k]
    return [{'text': meta[i]['text'], 'source': meta[i]['source'], 'file': meta[i].get('file', ''),
             'score': float(sims[i])} for i in top_idx]


# ─── Condition evaluation ─────────────────────────────────────────────────────

def _failed_dependency(definition, failed_cols):
    """T01: name of the failed cell this definition depends on ('' when none).

    Review ruling on the dependency semantics: a column with no InputColumns
    receives the earlier answers in its prompt (render_tag_prompt's
    full-context fall-through), so it depends on ANY earlier failed column of
    the row and stays empty — it must never receive the condition's default
    value, which would present a fabricated answer as real data. Independent
    means: no context (NO_CONTEXT_COLUMNS), or explicit InputColumns and a
    condition that do not name a failed column."""
    if not failed_cols:
        return ''
    cond_field = (definition.get('ConditionField') or '').strip()
    if cond_field in failed_cols:
        return cond_field
    tag_input_str = (definition.get('InputColumns') or '').strip()
    if not tag_input_str:
        # Unset InputColumns: the prompt falls through to the full context,
        # which includes every earlier generated column — any failed one
        # poisons it, so the cell stays empty.
        return sorted(failed_cols)[0]
    if tag_input_str == NO_CONTEXT_COLUMNS:
        # Explicitly zero context: nothing of the failed columns reaches the
        # prompt, unless the condition field names one (checked above).
        return ''
    wanted = {c.strip() for c in tag_input_str.split(',') if c.strip()}
    hit = failed_cols & wanted
    if hit:
        return sorted(hit)[0]
    return ''


def evaluate_condition(definition, full_context):
    field = definition.get('ConditionField', '').strip()
    if not field:
        return True
    actual = str(full_context.get(field, '')).strip()
    op     = definition.get('ConditionOp', '==').strip()
    cval   = definition.get('ConditionValue', '').strip()
    if op == '==':           return actual.lower() == cval.lower()
    if op == '!=':           return actual.lower() != cval.lower()
    if op == 'contains':     return cval.lower() in actual.lower()
    if op == 'not_contains': return cval.lower() not in actual.lower()
    if op == 'is_empty':     return actual == ''
    if op == 'is_not_empty': return actual != ''
    return True


# Weak/small local models often don't follow the "Best Answer: X" format
# call_llm_tagging expects, so the raw text it falls back to can carry
# formatting noise a stronger model wouldn't ("EVEN" vs "Even" vs "<EVEN>" vs
# "Best Answer: EVEN" vs "**YES**" vs markdown/asterisk emphasis). The
# persisted CSV value is left as-is — this only normalizes the key used to
# group answers for the live analytics tally, so a genuinely low-cardinality
# column (YES/NO, 0/1, A/B/C…) doesn't blow past the distinct-value cap
# purely from noise and disappear from the panel.
_CATEGORICAL_LABEL_PREFIX_RE = re.compile(r'^(?:best\s*answer|final\s*answer|answer)\s*[:=\-]\s*', re.IGNORECASE)
_CATEGORICAL_STRIP_CHARS = ' \t\r\n<>[]{}()"\'`.,;:!*_~#'


def _normalize_categorical_key(value):
    key = str(value).strip()
    key = _CATEGORICAL_LABEL_PREFIX_RE.sub('', key).strip()
    key = key.strip(_CATEGORICAL_STRIP_CHARS)
    return key.upper()


# ─── Core tagger ─────────────────────────────────────────────────────────────

def infer_resume_row(csv_path, output_definitions):
    """How many rows of an interrupted run are actually done, read straight
    off the _tagged.csv output rather than trusting done_rows/status in the
    project registry — those are only updated on an explicit pause or a
    clean finish, so a plain server kill mid-run (no pause clicked) would
    otherwise look like nothing had been done at all. Returns 0 if there's
    no output file yet or no output columns to check."""
    out_cols = [d['OutputColumn'] for d in output_definitions]
    if not out_cols:
        return 0
    base, _ = os.path.splitext(csv_path)
    tagged_path = base + "_tagged.csv"
    if not os.path.exists(tagged_path):
        return 0
    try:
        # T01 review: keep_default_na=False — the tagged file must be read with
        # pandas' default missing-value strings turned OFF, so 'N/A' (the v1
        # condition-false default), 'None', 'NA', 'null' and 'nan' answers read
        # back as values, not blanks (a blank-looking cell would be re-called by
        # a retry and miscounted as failed).
        df = read_csv_safe(tagged_path, keep_default_na=False)
    except Exception:
        return 0
    missing_cols = [c for c in out_cols if c not in df.columns]
    if missing_cols:
        return 0
    # Series.replace('nan', '') does not touch the string 'nan' produced by
    # astype(str) on a NaN cell — checking notna() first avoids relying on
    # that string round-trip at all.
    filled = df[out_cols].apply(lambda col: col.notna() & (col.astype(str).str.strip() != ''))
    complete_rows = filled.all(axis=1)
    # First incomplete row is the resume point; if every row is already
    # complete (or the file is empty), there's nothing left to redo.
    incomplete = complete_rows[~complete_rows]
    return int(incomplete.index[0]) if len(incomplete) else len(df)


def _cell_has_value(df, i, col):
    """T01 gap-filling: True when the cell already holds a value — a finished
    (row, column) from an earlier run that a restart must skip instead of
    re-calling. Empty/NaN cells are not "have value"."""
    try:
        val = df.at[i, col]
    except KeyError:
        return False
    if val is None:
        return False
    try:
        if pd.isna(val):
            return False
    except (TypeError, ValueError):
        pass
    return str(val).strip() != ''


def row_by_row_tagger(session_key, csv_path, config_path, input_columns,
                      output_definitions, project_id=None, mode='text', start_row=0):
    output_ready = False   # set once `df` holds everything the tagged file did
    try:
        base, ext = os.path.splitext(csv_path)
        tagged_path = base + "_tagged.csv"

        # done_rows in the project registry survives a process restart,
        # PROGRESS_STATUS/PAUSE_FLAGS do not (see tagging_view), so the tagged
        # file is what a continued run builds on.
        #
        # Image mode resumes by editing its tagged file in place when
        # start_row > 0. It has its own ERROR: retry flow.
        #
        # Text mode always reads the rows from the source file, so that a
        # resumed or retried cell gets the prompt a first run would have given
        # it, and takes only the output columns from the tagged file. That
        # holds at start_row == 0 too: a failure in row 0 puts the resume point
        # there, and the finished rows must not be tagged again.
        previous = None
        if mode == 'image' and start_row > 0 and os.path.exists(tagged_path):
            # keep_default_na=False: 'N/A', 'None' and friends are answers.
            # Empty output cells must be "" rather than NaN so a same-row
            # cross-column reference doesn't see the string "nan".
            df = read_csv_safe(tagged_path, keep_default_na=False, dtype=str).fillna("")
        else:
            # As written: '007' stays '007', 'N/A' is a value and an empty
            # cell is '' in the output, the prompts and the conditions.
            df = read_csv_safe(csv_path, keep_default_na=False, dtype=str)
            if mode != 'image' and os.path.exists(tagged_path):
                # dtype=str: '007' or '1.50' must come back as written.
                previous = read_csv_safe(tagged_path, keep_default_na=False, dtype=str)
                if not all(d['OutputColumn'] in previous.columns for d in output_definitions):
                    # The tag config changed since this file was written —
                    # start over rather than guess at missing columns.
                    previous = None
        total_rows = len(df)
        PROGRESS_STATUS[session_key] = new_run_progress(project_id, done=start_row, total=total_rows)

        # T02: one run, one server and model. Read once here and passed to
        # every model call, so editing the connection cannot split a column
        # between two models. Image generation has its own connection.
        conn = None
        if mode != 'image':
            conn = get_active_connection()
            PROGRESS_STATUS[session_key]['connection'] = conn

        # For image mode, generated images go in a sibling folder under media/;
        # cells store the path relative to MEDIA_ROOT (not just the folder's
        # basename) so results/logs still render correctly now that uploads
        # live under per-project subfolders rather than flat in media/.
        images_dir = base + "_images"
        images_rel = os.path.relpath(images_dir, settings.MEDIA_ROOT).replace(os.sep, '/')
        naming_column, image_format = _project_image_settings(project_id)
        if mode == 'image':
            os.makedirs(images_dir, exist_ok=True)

        cache.set(f"tagged_file_{session_key}", tagged_path, timeout=86400)
        PROGRESS_STATUS[session_key]["tagged_file"] = tagged_path

        # Establish both the answer column and its adjacent `_exp` explanation
        # column up front (before any row is processed), and keep them
        # interleaved in config order — so a run interrupted partway through
        # still leaves a consistent header, and the explanation for a tag is
        # always readable next to its answer without a separate log file.
        ordered_output_cols = []
        for definition in output_definitions:
            out_col = definition['OutputColumn']
            exp_col = out_col + '_exp'
            if out_col not in df.columns:
                df[out_col] = ""
            if exp_col not in df.columns:
                df[exp_col] = ""
            ordered_output_cols.extend([out_col, exp_col])
            # Grounded tags get an audit column recording which reference
            # chunks were retrieved for each row — the point of retrieval
            # here is judging data quality, so the user needs to see what
            # was compared against, not just trust the answer.
            if mode != 'image' and parse_retrieval_config(definition)['enabled']:
                src_col = out_col + '_sources'
                if src_col not in df.columns:
                    df[src_col] = ""
                ordered_output_cols.append(src_col)
        other_cols = [c for c in df.columns if c not in ordered_output_cols]
        df = df[other_cols + ordered_output_cols]
        # `inputs` is what the prompts and conditions read. In text mode it
        # stays as the first run saw it, while the output columns of `df` hold
        # only this project's answers: never values that were already in the
        # uploaded file under the same name.
        inputs = df
        if mode != 'image':
            inputs = df.copy()
            for col in ordered_output_cols:
                if previous is not None and col in previous.columns:
                    df[col] = previous[col].reindex(df.index).fillna("")
                else:
                    df[col] = ""
        df.to_csv(tagged_path, index=False)
        output_ready = True

        context_cols = [c for c in input_columns if c in df.columns] if input_columns else list(df.columns)

        # First original data column, shown in the live log header ("[Row 3:
        # <value>]") so a row reads by its natural key instead of just an index.
        row_key_col = other_cols[0] if other_cols else (df.columns[0] if len(df.columns) else None)

        output_col_names = [d['OutputColumn'] for d in output_definitions]
        system_prompt = (
            f"You are an AI-powered CSV Tagger.\n"
            f"You receive one row at a time from a dataset with {total_rows} rows.\n"
            f"Input fields per row: {', '.join(context_cols)}.\n"
            f"Output fields being generated in order: {', '.join(output_col_names)}.\n"
            f"Some rows include previously generated fields — treat them as facts.\n"
            f"Answer the user-defined task precisely.\n"
            f"Always format your response as:\n"
            f"Best Answer: <your answer>\n"
            f"Explanation: <brief reason>"
        )

        if project_id:
            update_project(project_id, status='running', total_rows=total_rows, session_key=session_key)

        # T01: circuit breaker for text mode — consecutive_failures counts LLM
        # calls that failed one after another (a success resets it); five in a
        # row means the model server is not answering and the run stops with
        # an 'error: …' status instead of burning every remaining row.
        consecutive_failures = 0
        fail_reason = ''
        run_stopped = False

        for i in range(start_row, total_rows):
            if CANCEL_FLAGS.get(session_key, False):
                break
            row             = inputs.loc[i]
            row_context     = {c: row[c] for c in context_cols}
            all_row_context = {c: row[c] for c in inputs.columns}  # every CSV column
            generated       = {}
            generated_detail = {}
            # Output columns of THIS row whose LLM call failed — later columns
            # in the row that consume one of these stay empty (see below).
            failed_cols = set()

            for definition in output_definitions:
                out_col = definition['OutputColumn']

                # full_context: globally selected cols + AI-generated cols (for conditions + default prompt)
                full_context = {**row_context, **generated}
                # all_context: every CSV col + AI-generated cols (for per-tag overrides)
                all_context  = {**all_row_context, **generated}

                # Per-tag column filter: draws from all_context so any CSV column is reachable
                rendered_prompt, display_context = render_tag_prompt(definition, full_context, all_context)

                # T01 gap-filling: a (row, column) that already holds a value
                # (loaded from an earlier run's tagged output) is finished —
                # skip it instead of re-calling the model. Text mode only;
                # image mode has its own ERROR: retry flow.
                # Review finding 2: fill generated/generated_detail from the
                # existing value and the _exp column exactly as the non-skip
                # path below would — a bare `continue` here left later columns
                # of the row without the skipped cell's context (its prompt
                # lines and, for a condition column, the send-context block),
                # so a retried cell got a different prompt from the run it
                # repairs.
                if previous is not None and _cell_has_value(previous, i, out_col):
                    existing_value = df.at[i, out_col]
                    generated[out_col] = existing_value
                    generated_detail[out_col] = {
                        'prompt':      rendered_prompt,
                        'best_answer': existing_value,
                        'explanation': df.at[i, out_col + '_exp'],
                    }
                    continue

                # Retrieval-augmented grounding: query the project's reference
                # index (if this tag has it enabled) with the same columns
                # already feeding the prompt, and splice the top matches in
                # as a distinct block — consistent with the plain-text
                # context dump rather than JSON or a templating engine.
                retrieval_cfg = parse_retrieval_config(definition) if mode != 'image' else {'enabled': False, 'top_k': 3}
                retrieved_chunks = []
                if retrieval_cfg['enabled'] and project_id:
                    query_text = " ".join(str(v) for v in display_context.values())
                    retrieved_chunks = retrieve_reference_chunks(
                        project_id, query_text, top_k=retrieval_cfg['top_k'], conn=conn)

                user_prompt = (
                    f"Row {i+1}/{total_rows}:\n"
                    + "\n".join(f"  {k}: {v}" for k, v in display_context.items())
                )
                if retrieved_chunks:
                    user_prompt += (
                        "\n\nReference Data (retrieved — ground your answer in this, not just the row above):\n"
                        + "\n".join(f"  [{n+1}] ({c['source']}) {c['text']}" for n, c in enumerate(retrieved_chunks))
                    )
                user_prompt += (
                    f"\n\nTask: {rendered_prompt}\n\n"
                    f"Best Answer: <your answer>\n"
                    f"Explanation: <brief reason>"
                )

                send_context = definition.get('SendContext', '').strip() == '1'
                cond_field   = definition.get('ConditionField', '').strip()
                if send_context and cond_field and cond_field in generated_detail:
                    d = generated_detail[cond_field]
                    user_prompt += (
                        f"\n\n--- Context from '{cond_field}' (condition column) ---"
                        f"\nPrompt used: {d['prompt']}"
                        f"\nAnswer: {d['best_answer']}"
                        f"\nExplanation: {d['explanation']}"
                        f"\n---"
                    )

                image_url = ''
                image_urls = []
                image_meta = None
                # T01 (review ruling): a cell that failed earlier in this row
                # poisons every later column that depends on it — as condition
                # field, as explicitly selected input context, or (for a column
                # with no InputColumns) via the full-context fall-through. Such
                # a cell stays EMPTY — it must never receive the condition's
                # default value, which would pass a fabricated answer off as
                # real data. Text mode only.
                dep_of = '' if mode == 'image' else _failed_dependency(definition, failed_cols)
                if dep_of:
                    best_answer = ''
                    explanation = f"FAILED: skipped — depends on '{dep_of}', which failed"
                    failed_cols.add(out_col)
                    PROGRESS_STATUS[session_key]["failed_cells"] += 1
                elif evaluate_condition(definition, all_context):
                    if mode == 'image':
                        best_answer, explanation, image_url, all_paths, image_meta = _generate_image_for_tag(
                            definition, rendered_prompt, images_dir, images_rel,
                            i, out_col, session_key, project_id, tagged_path,
                            row_data=all_context, naming_column=naming_column, image_format=image_format,
                        )
                        image_urls = [settings.MEDIA_URL + p for p in all_paths]
                    else:
                        best_answer, explanation, usage = call_llm_tagging(
                            system_prompt, user_prompt, conn=conn)
                        if best_answer is None:
                            # A failed call is not an answer: the cell stays
                            # empty, the failure is never recorded in the stats
                            # and never tallied in the live analytics.
                            failed_cols.add(out_col)
                            consecutive_failures += 1
                            fail_reason = explanation
                            explanation = f"FAILED: {explanation}"
                            best_answer = ''
                            PROGRESS_STATUS[session_key]["failed_cells"] += 1
                            if consecutive_failures >= MAX_CONSECUTIVE_LLM_FAILURES:
                                run_stopped = True
                        else:
                            consecutive_failures = 0
                            record_stat(
                                usage['host'], usage['port'], usage['model'],
                                session_key, project_id,
                                usage['prompt_tokens'], usage['completion_tokens'], usage['elapsed_sec'],
                            )
                            ps = PROGRESS_STATUS[session_key]
                            ps['prompt_tokens']     += usage['prompt_tokens']
                            ps['completion_tokens'] += usage['completion_tokens']
                            ps['llm_time_sec']      += usage['elapsed_sec']
                else:
                    best_answer = definition.get('DefaultValue', '').strip() or 'N/A'
                    explanation = (
                        f"Condition not met — "
                        f"{definition.get('ConditionField','')} "
                        f"{definition.get('ConditionOp','')} "
                        f"'{definition.get('ConditionValue','')}' was false. "
                        f"Default value used."
                    )

                df.at[i, out_col] = best_answer
                df.at[i, out_col + '_exp'] = explanation
                if retrieval_cfg['enabled'] and (out_col + '_sources') in df.columns:
                    df.at[i, out_col + '_sources'] = "; ".join(c['source'] for c in retrieved_chunks)
                generated[out_col] = best_answer
                generated_detail[out_col] = {
                    'prompt':      rendered_prompt,
                    'best_answer': best_answer,
                    'explanation': explanation,
                }

                # Tallies feed the "live analytics" stacked bar — only
                # meaningful for low-cardinality outputs, so columns that
                # blow past a handful of distinct values (free text) just
                # keep growing an entry that the progress endpoint later
                # filters out. Grouped by normalized key so formatting noise
                # doesn't fragment one semantic answer into several.
                val_key = _normalize_categorical_key(best_answer)
                if val_key:
                    col_stats = PROGRESS_STATUS[session_key]["column_stats"].setdefault(out_col, {})
                    col_stats[val_key] = col_stats.get(val_key, 0) + 1

                log_entry = {
                    "row_index":   i,
                    "row_key":     str(all_row_context.get(row_key_col, '')) if row_key_col else '',
                    "column":      out_col,
                    "prompt":      rendered_prompt,
                    "best_answer": best_answer,
                    "explanation": explanation,
                }

                # live_logs carry extra image_url/image_urls for the frontend
                # (image_urls has every candidate when num_images > 1, for the
                # grid thumbnail strip); log_entry above keeps its fixed base
                # schema. retrieved_sources is similarly UI-only — the CSV's
                # audit trail is the `_sources` column above.
                live_entry = dict(log_entry)
                live_entry["image_url"] = image_url
                live_entry["image_urls"] = image_urls
                live_entry["image_meta"] = image_meta
                live_entry["retrieved_sources"] = [c['source'] for c in retrieved_chunks]
                live = PROGRESS_STATUS[session_key]["live_logs"]
                # Numbered from 1 over the whole run: the progress endpoint's
                # cursor must keep counting after old entries are dropped.
                live_entry["seq"] = live[-1]["seq"] + 1 if live else 1
                live.append(live_entry)
                if len(live) > 100:
                    live.pop(0)

                # T01: five consecutive failed LLM calls — stop the run before
                # spending any more time on it (status set after the loops).
                if run_stopped:
                    break

                # Pause check (after each tag, not just each row). Also bails
                # out immediately if the project was deleted out from under
                # this (possibly paused) thread — CANCEL_FLAGS is what wakes
                # it up in that case, since PAUSE_FLAGS alone would leave it
                # sleeping forever.
                was_paused = False
                while PAUSE_FLAGS.get(session_key, False) and not CANCEL_FLAGS.get(session_key, False):
                    if not was_paused:
                        PROGRESS_STATUS[session_key]['status'] = 'paused'
                        if project_id:
                            update_project(project_id, status='paused', done_rows=i)
                        was_paused = True
                    time.sleep(0.5)
                if was_paused and not CANCEL_FLAGS.get(session_key, False):
                    if project_id:
                        update_project(project_id, status='running')

                if CANCEL_FLAGS.get(session_key, False):
                    break

            if CANCEL_FLAGS.get(session_key, False):
                break

            df.to_csv(tagged_path, index=False)
            PROGRESS_STATUS[session_key]["done"]        = i + 1
            PROGRESS_STATUS[session_key]["status"]      = f"Processing row {i + 1}/{total_rows}"
            PROGRESS_STATUS[session_key]["last_update"] = time.time()

            # T01: after the row counter above, so a stopped run reports the
            # rows it actually went through (five failed calls = five rows).
            if run_stopped:
                break

        if CANCEL_FLAGS.pop(session_key, False):
            # Either the project was deleted (its files are gone — don't
            # touch disk again) or the user hit Stop (project still exists,
            # but every completed row up to here was already flushed to
            # tagged_path by the per-row save above, so there's nothing left
            # to write). Either way, just record where it stopped.
            PAUSE_FLAGS.pop(session_key, None)
            PROGRESS_STATUS[session_key]["status"]      = "cancelled"
            PROGRESS_STATUS[session_key]["last_update"] = time.time()
            if project_id:
                update_project(project_id, status='cancelled', done_rows=PROGRESS_STATUS[session_key]["done"])
            return

        if run_stopped:
            # T01: MAX_CONSECUTIVE_LLM_FAILURES failed calls in a row — the
            # model server is not answering. Record the reason, keep the empty
            # cells empty (a failure is never stored as a value) and stop.
            df.to_csv(tagged_path, index=False)
            PROGRESS_STATUS[session_key]["status"]      = f"error: model server not answering: {fail_reason}"
            PROGRESS_STATUS[session_key]["last_update"] = time.time()
            if project_id:
                update_project(project_id, status='error', done_rows=PROGRESS_STATUS[session_key]["done"])
            print(f"Tagging stopped after {MAX_CONSECUTIVE_LLM_FAILURES} consecutive "
                  f"failed LLM calls: {fail_reason}")
            return

        df.to_csv(tagged_path, index=False)
        PROGRESS_STATUS[session_key]["status"]      = "finished"
        PROGRESS_STATUS[session_key]["done"]        = total_rows
        PROGRESS_STATUS[session_key]["last_update"] = time.time()

        if project_id:
            update_project(project_id, status='finished', done_rows=total_rows, total_rows=total_rows)

    except Exception as e:
        PROGRESS_STATUS[session_key]["status"]      = f"error: {str(e)}"
        PROGRESS_STATUS[session_key]["last_update"] = time.time()
        print(f"Tagging Error: {e}")
        if project_id:
            update_project(project_id, status='error')
        try:
            if output_ready:
                df.to_csv(tagged_path, index=False)
        except Exception as save_error:
            print(f"ERROR: Failed to save partial progress: {save_error}")


# ─── Helpers ─────────────────────────────────────────────────────────────────

def cleanup_abandoned_sessions(force_cleanup_hours=24):
    current_time     = time.time()
    cleanup_threshold = force_cleanup_hours * 3600
    abandoned = [
        k for k, data in PROGRESS_STATUS.items()
        if (current_time - data.get("start_time", current_time)) > cleanup_threshold
        and data.get("status", "") in ("finished", "Completed")
        or data.get("status", "").startswith("error")
    ]
    for k in abandoned:
        del PROGRESS_STATUS[k]
