# tagger_app/views.py
import threading
import json
import uuid
import os
import re
import time
from itertools import zip_longest

from django.shortcuts import render, redirect
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.http import JsonResponse, HttpResponse
from django.core.cache import cache
import pandas as pd

from .forms import UploadForm
from .utils import (
    PROGRESS_STATUS,
    PAUSE_FLAGS,
    CANCEL_FLAGS,
    row_by_row_tagger,
    claim_run,
    live_run_key,
    is_live_status,
    infer_resume_row,
    load_config_file,
    save_config_file,
    load_config_guide_markdown,
    LLM_CACHE_KEYS,
    IMAGE_CACHE_KEYS,
    get_active_connection,
    get_llm_server_status,
    load_connections,
    save_connection,
    get_llm_host_capability,
    get_llm_disk_usage,
    get_llm_models,
    start_llm_model_download,
    llm_download_status,
    delete_llm_model,
    load_projects,
    save_project,
    update_project,
    delete_project,
    get_project,
    create_image_test_run_project,
    get_host_stats,
    read_csv_safe,
    convert_upload_to_csv,
    load_image_connections,
    save_image_connection,
    get_active_image_connection,
    get_image_capability,
    get_image_models,
    get_downloaded_image_models,
    start_image_download,
    image_download_status,
    get_image_loras,
    get_downloaded_image_loras,
    start_image_lora_download,
    get_image_schedulers,
    get_image_server_health,
    get_image_server_status,
    get_image_server_metrics,
    request_image_generation_cancel,
    get_disk_usage,
    summarize_image_run_settings,
    get_aspect_ratio_presets,
    load_style_presets,
    render_tag_prompt,
    estimate_image_generation,
    regenerate_image_cell,
    list_image_candidates,
    select_image_candidate,
    load_review_state,
    set_review_state,
    BULK_RETRY_STATUS,
    bulk_retry_errors,
    bulk_retry_selected,
    compare_models_generate,
    images_dir_for_tagged_path,
    tagged_path_for_project,
    build_gallery_items,
    build_gallery_zip,
    REFERENCE_INDEX_STATUS,
    build_reference_index,
    get_reference_manifest,
    reference_index_is_stale,
    list_reference_files,
    add_reference_file,
    remove_reference_file,
    estimate_reference_chunk_count,
    _human_bytes,
)


def _resolve_project_context(request):
    """(tagged_file, config_path, session_key, project_id) — resolved from an
    explicit `project_id` (POST or GET; used by the Gallery, which has no
    active Django session for whichever project's cards it's showing) or,
    when absent, from the current session (Results page). Returns all-None
    when neither resolves to an existing tagged file."""
    project_id = (request.POST.get('project_id') or request.GET.get('project_id') or '').strip()
    if project_id:
        proj = get_project(project_id)
        if not proj:
            return None, None, None, None
        tagged_file = tagged_path_for_project(proj)
        if not tagged_file or not os.path.exists(tagged_file):
            return None, None, None, None
        return tagged_file, proj.get('config_path', ''), proj.get('session_key') or None, project_id

    session_key = request.session.get('tagging_session_key')
    tagged_file = cache.get(f"tagged_file_{session_key}") if session_key else None
    if not tagged_file or not os.path.exists(tagged_file):
        return None, None, None, None
    return tagged_file, request.session.get('config_filepath'), session_key, request.session.get('project_id')


def _project_mode(request):
    """Authoritative mode ('text' | 'image') for the session's current project."""
    pid = request.session.get('project_id')
    if pid:
        proj = next((p for p in load_projects() if str(p['project_id']) == str(pid)), None)
        if proj:
            return proj.get('mode', 'text') or 'text'
    return request.session.get('project_mode', 'text') or 'text'


def _resolve_input_columns(request):
    """T01 review finding 4: the input columns for the session's current
    project, or None when the state is unknown.

    The browser session is not authoritative: project_open_view does not
    restore it, so a stale session from another project leaks into the run
    (reopen-A-after-B sends B's columns — an empty prompt — and an empty
    session sends every column, excluded ones included). define_columns_view
    saves the columns with the project; that saved value wins. The session
    is only a fallback for projects whose registry row predates the
    input_columns column. Callers must REFUSE the run when this returns
    None — guessing would send the wrong context to the model.

    Review round 2: the saved value is a JSON list, never comma-joined —
    column names may contain commas ('Age, years') or leading spaces (' note'
    from a header 'id, note'), and a numeric-looking name ('2020') was
    mangled to '2020.0' by the registry's type inference. Names are used
    exactly as saved — never stripped. '' means never saved (fall back to
    the session); '[]' means saved with none selected: an empty list is
    returned and the run uses ALL columns, like main."""
    pid = request.session.get('project_id')
    if pid:
        proj = get_project(pid)
        if proj:
            saved = str(proj.get('input_columns') or '')
            if saved.strip():
                try:
                    cols = json.loads(saved)
                except ValueError:
                    cols = None
                if isinstance(cols, list):
                    return [str(c) for c in cols]
    session_cols = request.session.get('input_columns') or []
    if session_cols:
        return [str(c) for c in session_cols if str(c).strip()]
    return None


# ─── Starting a run ──────────────────────────────────────────────────────────

def _start_run(request, start_row=None):
    """Start a run for the session's project and point the session at it.

    The only place a tagging thread is created. Only POST handlers call it:
    opening a page must never start work.

    Returns (outcome, session_key). 'started': a new run. 'live': a run is
    already working on this project, so nothing was started and session_key
    is that run's. 'no_csv' or 'no_inputs': why it cannot start."""
    csv_path = request.session.get('csv_filepath')
    if not csv_path or not os.path.exists(csv_path):
        return 'no_csv', None
    input_columns = _resolve_input_columns(request)
    if input_columns is None:
        return 'no_inputs', None
    config_path = request.session.get('config_filepath')
    config_data = load_config_file(config_path) if config_path else []
    project_id = request.session.get('project_id')
    mode = _project_mode(request)
    if start_row is None:
        # Read the resume point off the tagged file: done_rows in the registry
        # is not updated when the process is killed mid-run.
        start_row = infer_resume_row(csv_path, config_data) if project_id else 0

    session_key = str(uuid.uuid4())
    live_key = claim_run(session_key, project_id)
    if live_key:
        return 'live', live_key
    request.session['tagging_session_key'] = session_key
    threading.Thread(
        target=row_by_row_tagger,
        args=(session_key, csv_path, config_path, input_columns, config_data),
        kwargs={'project_id': project_id, 'mode': mode, 'start_row': start_row},
        daemon=True,
    ).start()
    return 'started', session_key


def _start_and_show(request):
    """Start (or join) the run of the session's project, then redirect to
    the page that shows it."""
    outcome, session_key = _start_run(request)
    if outcome == 'no_csv':
        return redirect('upload_file')
    if outcome == 'no_inputs':
        return redirect('define_columns')
    request.session['tagging_session_key'] = session_key
    return redirect('tagging')


# ─── LLM status (sidebar poll) ───────────────────────────────────────────────

def llm_status_view(request):
    request_count = cache.get(LLM_CACHE_KEYS["requests"], 0)
    total_time    = cache.get(LLM_CACHE_KEYS["total_time"], 0.0)
    avg_speed     = (total_time / request_count) if request_count > 0 else 0.0
    return JsonResponse({
        "status":     "Connected" if request_count > 0 else "Idle",
        "model":      get_active_connection()['model'],
        "requests":   request_count,
        "total_time": f"{total_time:.2f} sec",
        "avg_speed":  f"{avg_speed:.2f} sec/request",
    })


# ─── Home / Projects dashboard ───────────────────────────────────────────────

def _run_badge(status, live):
    """One of running, paused, finished, stopped, error, idle. `live` says the
    status comes from a run held by this process, not from the registry."""
    status = str(status or '')
    if status.startswith('error'):
        return 'error'
    if status == 'finished':
        return 'finished'
    if status == 'cancelled':
        return 'stopped'
    if live:
        # 'running', 'Processing row i/N', 'stopping'
        return 'paused' if status == 'paused' else 'running'
    if status in ('running', 'paused', 'stopping'):
        return 'stopped'  # the process that was running it is gone
    return 'idle'


def home_view(request):
    projects = load_projects()
    for p in projects:
        sk = live_run_key(p['project_id']) or p.get('session_key', '')
        ps = PROGRESS_STATUS.get(sk) if sk else None
        if ps:
            p['live_done']   = ps['done']
            p['live_total']  = ps['total']
            p['live_status'] = ps['status']
        else:
            p['live_done']   = p.get('done_rows', 0)
            p['live_total']  = p.get('total_rows', 0)
            p['live_status'] = p.get('status', 'idle')
        p['badge'] = _run_badge(p['live_status'], live=ps is not None)

    return render(request, 'home.html', {
        'projects':         projects,
        'host_stats':       get_host_stats(),
        'active_connection': get_active_connection(),
    })


def project_open_view(request, project_id):
    """Set session context for a project and redirect to the right page."""
    projects = load_projects()
    project  = next((p for p in projects if str(p['project_id']) == project_id), None)
    if not project:
        return redirect('home')

    if request.session.get('project_id') != project['project_id']:
        # The other project's run must not answer for this one.
        request.session.pop('tagging_session_key', None)
    request.session['csv_filepath']    = project['csv_path']
    request.session['config_filepath'] = project['config_path'] or None
    request.session['project_id']      = project['project_id']
    request.session['project_mode']    = project.get('mode', 'text')

    action = request.GET.get('action', 'auto')

    if action == 'edit':
        return redirect('define_columns')

    if action == 'results':
        if project.get('session_key'):
            request.session['tagging_session_key'] = project['session_key']
        return redirect('results')

    if action == 'monitor':
        sk = project.get('session_key', '')
        if sk and sk in PROGRESS_STATUS:
            request.session['tagging_session_key'] = sk
        # Opening the tagging page starts nothing, run or no run.
        return redirect('tagging')

    # auto: pick best action based on status
    status = project.get('status', 'idle')
    if status in ('running', 'paused') and project.get('session_key'):
        request.session['tagging_session_key'] = project['session_key']
        return redirect('tagging')
    if status == 'finished' and project.get('session_key'):
        request.session['tagging_session_key'] = project['session_key']
        return redirect('results')
    return redirect('define_columns')


def delete_project_view(request, project_id):
    if request.method == 'POST':
        delete_project(project_id)
    return redirect('home')


# ─── Upload ──────────────────────────────────────────────────────────────────

def _save_reference_files(project_id, project_dir, uploaded_files):
    """Save each uploaded reference file into media/<project_id>/reference/
    and register it in the RAG project registry (rag_projects.json) — the
    entry point both the initial Upload page and Define Columns' "Add
    files" action go through, so a project can accumulate as many
    reference files as the user wants, at any time."""
    ref_dir = os.path.join(project_dir, 'reference')
    os.makedirs(ref_dir, exist_ok=True)
    fs = FileSystemStorage(location=ref_dir)
    for uf in uploaded_files:
        name = uf.name
        base, ext = os.path.splitext(name)
        candidate = name
        n = 1
        while os.path.exists(os.path.join(ref_dir, candidate)):
            candidate = f"{base}_{n}{ext}"
            n += 1
        fs.save(candidate, uf)
        path = convert_upload_to_csv(os.path.join(ref_dir, candidate))
        file_type = os.path.splitext(path)[1].lower().lstrip('.')
        add_reference_file(project_id, os.path.basename(path), path, file_type, os.path.getsize(path))


def upload_file_view(request):
    if request.method == 'POST':
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            csv_file        = form.cleaned_data['csv_file']
            config_file     = form.cleaned_data.get('config_file')
            reference_files = request.FILES.getlist('reference_files')
            mode        = 'image' if request.POST.get('mode') == 'image' else 'text'

            # Each project gets its own media/<project_id>/ folder so two
            # uploads sharing a filename (e.g. two "test.csv" runs) never
            # collide on disk or bleed stale rows/images into each other.
            # Anchored to MEDIA_ROOT (not a bare relative 'media/...') so it
            # lands in the right place regardless of the server's cwd — a
            # relative path here previously put new projects outside
            # MEDIA_ROOT whenever manage.py was launched from the repo root
            # (as CLAUDE.md's documented command does), leaving every
            # download link 404ing (and being saved as a bogus "csv").
            project_id  = str(uuid.uuid4())
            project_dir = os.path.join(settings.MEDIA_ROOT, project_id)
            os.makedirs(project_dir, exist_ok=True)

            fs       = FileSystemStorage(location=project_dir)
            csv_path = os.path.join(project_dir, csv_file.name)
            fs.save(csv_file.name, csv_file)
            csv_path = convert_upload_to_csv(csv_path)

            if config_file:
                config_path = os.path.join(project_dir, config_file.name)
                fs.save(config_file.name, config_file)
                config_path = convert_upload_to_csv(config_path)
            else:
                config_path = None

            if reference_files:
                _save_reference_files(project_id, project_dir, reference_files)

            request.session['csv_filepath']    = csv_path
            request.session['config_filepath'] = config_path
            request.session['project_mode']    = mode
            request.session['project_id']      = project_id
            # A brand-new upload must never resume a previous project's
            # tagging run — without this, tagging_view's "monitor-only"
            # branch would find the old (possibly paused/deleted) session
            # still alive in PROGRESS_STATUS and reattach to it instead of
            # starting a fresh run for this project.
            request.session.pop('tagging_session_key', None)

            save_project(
                project_id=project_id,
                name=os.path.splitext(csv_file.name)[0],
                csv_path=csv_path,
                config_path=config_path or '',
                mode=mode,
            )

            return redirect('define_columns')
    else:
        form = UploadForm()

    return render(request, 'upload.html', {'form': form})


# ─── Define columns ──────────────────────────────────────────────────────────

def define_columns_view(request):
    csv_path    = request.session.get('csv_filepath')
    config_path = request.session.get('config_filepath')

    if not csv_path or not os.path.exists(csv_path):
        return redirect('upload_file')

    df          = read_csv_safe(csv_path)
    all_columns = df.columns.tolist()
    config_data = load_config_file(config_path)
    mode        = _project_mode(request)

    if request.method == 'POST':
        input_cols       = request.POST.getlist('input_columns')
        output_cols      = request.POST.getlist('output_column')
        prompts          = request.POST.getlist('prompt_template')
        condition_fields = request.POST.getlist('condition_field')
        condition_ops    = request.POST.getlist('condition_op')
        condition_values = request.POST.getlist('condition_value')
        default_values   = request.POST.getlist('default_value')
        send_contexts    = request.POST.getlist('send_context')
        tag_input_cols   = request.POST.getlist('tag_input_cols')
        image_params     = request.POST.getlist('image_params')
        retrieval_configs = request.POST.getlist('retrieval_config')
        node_xs          = request.POST.getlist('node_x')
        node_ys          = request.POST.getlist('node_y')
        image_naming_col = request.POST.get('image_naming_column', '').strip()
        image_format     = (request.POST.get('image_format', '').strip() or 'png').lower()

        new_config = []
        # zip_longest: image_params/node_x/node_y/retrieval_config are absent in some
        # contexts (fills to ''); other arrays are always one-per-card thanks to the
        # mirrored-hidden inputs.
        for oc, pt, cf, cop, cv, dv, sc, tic, ip, rc, nx, ny in zip_longest(
            output_cols, prompts,
            condition_fields, condition_ops, condition_values, default_values,
            send_contexts, tag_input_cols, image_params, retrieval_configs, node_xs, node_ys,
            fillvalue='',
        ):
            if (oc or '').strip() and (pt or '').strip():
                new_config.append({
                    "OutputColumn":   oc.strip(),
                    "PromptTemplate": pt.strip(),
                    "ConditionField": (cf or '').strip(),
                    "ConditionOp":    (cop or '').strip(),
                    "ConditionValue": (cv or '').strip(),
                    "DefaultValue":   (dv or '').strip(),
                    "SendContext":    (sc or '').strip(),
                    "InputColumns":   (tic or '').strip(),
                    "ImageParams":    (ip or '').strip(),
                    "RetrievalConfig": (rc or '').strip(),
                    "NodeX":          (nx or '').strip(),
                    "NodeY":          (ny or '').strip(),
                })

        if not config_path:
            base, _ = os.path.splitext(csv_path)
            config_path = base + "_config.csv"
            request.session['config_filepath'] = config_path

        save_config_file(config_path, new_config)
        request.session['input_columns'] = input_cols

        # Update project with config path (+ image-mode naming/format settings)
        project_id = request.session.get('project_id')
        if project_id:
            update_kwargs = {'config_path': config_path,
                             # T01 review finding 4: save the input columns
                             # WITH the project — runs resolve them from the
                             # registry, not from this browser's session.
                             # Round 2: a JSON list, not comma-joined —
                             # names may contain commas ('Age, years') or
                             # leading spaces (' note'), and stripping them
                             # would silently drop the columns from the run.
                             'input_columns': json.dumps(input_cols)}
            if mode == 'image':
                update_kwargs['image_naming_column'] = image_naming_col
                update_kwargs['image_format'] = image_format
            update_project(project_id, **update_kwargs)

        # "Test Run" — duplicate this project into a throwaway copy holding
        # 5 random rows and switch into it, instead of starting the real
        # (potentially long, potentially flaky) run against the whole file.
        # The config just saved above is what gets copied, so the test run
        # always reflects exactly what's on screen right now.
        if mode == 'image' and project_id and request.POST.get('test_run') == '1':
            base_name = (get_project(project_id) or {}).get('name') \
                or os.path.splitext(os.path.basename(csv_path))[0]
            test_pid, test_csv, test_cfg = create_image_test_run_project(
                csv_path, config_path, base_name, image_naming_col, image_format,
            )
            update_project(test_pid, input_columns=json.dumps(input_cols))
            request.session['csv_filepath']    = test_csv
            request.session['config_filepath'] = test_cfg
            request.session['project_id']      = test_pid
            request.session['project_mode']    = 'image'
            request.session.pop('tagging_session_key', None)

        return _start_and_show(request)

    project_id = request.session.get('project_id')
    proj       = get_project(project_id) if project_id else None

    reference_files = list_reference_files(project_id) if project_id else []
    for f in reference_files:
        f['size_human'] = _human_bytes(f.get('size_bytes', 0))
    reference_manifest = get_reference_manifest(project_id) if (project_id and reference_files) else None
    if reference_manifest:
        # Already indexed — the manifest's count is authoritative, no need
        # to re-parse every file on every page load.
        reference_chunk_count = reference_manifest.get('chunk_count', 0)
    elif reference_files:
        # Not indexed yet (or files changed since the last build) — cheap
        # pure-parsing preview of how much Build Index will process.
        reference_chunk_count, _ = estimate_reference_chunk_count(project_id)
    else:
        reference_chunk_count = 0

    context = {
        'columns':       all_columns,
        'columns_json':  json.dumps(all_columns),
        # The project's saved choice, not whatever this browser saved last.
        'selected_columns': _resolve_input_columns(request) or [],
        'config_data':   config_data,
        'mode':          mode,
        'image_models':  [],
        'image_loras':   [],
        'style_presets': [],
        'schedulers':    [],
        'aspect_presets': [],
        'row_count':     len(df),
        'reference_files': reference_files,
        'reference_ready':    bool(reference_manifest) and not reference_index_is_stale(project_id) if reference_files else False,
        # "stale" is distinct from "never built" — only true once a manifest
        # exists but no longer matches the active embedding model, so the
        # UI can tell "Not indexed yet" apart from "Rebuild needed".
        'reference_stale':    bool(reference_manifest) and reference_index_is_stale(project_id) if reference_files else False,
        'reference_chunk_count': reference_chunk_count,
        'embedding_model':    (get_active_connection().get('embedding_model') or ''),
    }
    if mode == 'image':
        context['image_models']   = get_downloaded_image_models()
        context['image_loras']    = get_downloaded_image_loras()
        context['style_presets']  = load_style_presets()
        context['schedulers']     = get_image_schedulers()
        context['aspect_presets'] = get_aspect_ratio_presets()
        context['active_image_connection'] = get_active_image_connection()

        # Naming column duplicate counts — surfaced next to the naming-column
        # picker so users see the collision risk before they start a run.
        dup_counts = {
            col: int(df[col].astype(str).duplicated(keep=False).sum())
            for col in all_columns
        }
        context['dup_counts_json'] = json.dumps(dup_counts)

        context['image_naming_column'] = (proj.get('image_naming_column', '') if proj else '') or ''
        context['image_format'] = (proj.get('image_format', '') if proj else '') or 'png'
    return render(request, 'define_columns.html', context)


def estimate_image_view(request):
    """'Preview & Estimate' — run ONE real generation with the tag's current
    (possibly unsaved) settings against row 0 of the CSV, then extrapolate a
    total-time estimate from that real per-image cost."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    csv_path = request.session.get('csv_filepath')
    if not csv_path or not os.path.exists(csv_path):
        return JsonResponse({'success': False, 'error': 'No CSV loaded.'}, status=400)

    prompt_template = request.POST.get('prompt_template', '').strip()
    if not prompt_template:
        return JsonResponse({'success': False, 'error': 'Prompt template is required.'}, status=400)

    tag_input_cols = request.POST.get('tag_input_cols', '').strip()
    global_cols     = [c.strip() for c in request.POST.get('global_input_columns', '').split(',') if c.strip()]

    try:
        image_params = json.loads(request.POST.get('image_params') or '{}')
        if not isinstance(image_params, dict):
            image_params = {}
    except (ValueError, TypeError):
        image_params = {}

    df = read_csv_safe(csv_path)
    if df.empty:
        return JsonResponse({'success': False, 'error': 'CSV has no rows.'}, status=400)

    row0 = df.iloc[0]
    context_cols = [c for c in global_cols if c in df.columns] if global_cols else list(df.columns)
    full_context = {c: row0[c] for c in context_cols}
    all_context  = {c: row0[c] for c in df.columns}
    definition   = {'PromptTemplate': prompt_template, 'InputColumns': tag_input_cols}
    rendered_prompt, _ = render_tag_prompt(definition, full_context, all_context)

    elapsed_sec, image_url, error = estimate_image_generation(rendered_prompt, image_params)
    if error:
        return JsonResponse({'success': False, 'error': error})

    num_images = max(1, int(image_params.get('num_images') or 1))
    row_count  = len(df)

    return JsonResponse({
        'success':            True,
        'elapsed_sec':        round(elapsed_sec, 2),
        'image_url':          image_url,
        'row_count':          row_count,
        'num_images':         num_images,
        'total_estimate_sec': round(elapsed_sec * row_count * num_images, 1),
        'rendered_prompt':    rendered_prompt,
    })


# ─── Reference data (retrieval) ──────────────────────────────────────────────

def build_reference_index_view(request):
    """Kick off the one-time (per embedding model, per file set) index
    build for a project's attached reference file(s) — one combined index
    across all of them. Mirrors bulk_retry_view's background-thread +
    polled-status pattern."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    project_id = request.session.get('project_id')
    if not project_id:
        return JsonResponse({'success': False, 'error': 'No project in session.'}, status=400)

    t = threading.Thread(target=build_reference_index, args=(project_id,), daemon=True)
    t.start()
    return JsonResponse({'success': True})


def reference_index_status_view(request):
    project_id = request.session.get('project_id')
    status = REFERENCE_INDEX_STATUS.get(project_id) if project_id else None
    if not status:
        manifest = get_reference_manifest(project_id) if project_id else None
        if manifest:
            return JsonResponse({'success': True, 'status': 'finished', 'done': manifest['chunk_count'],
                                 'total': manifest['chunk_count'], 'message': '',
                                 'elapsed': 0, 'remaining': None})
        return JsonResponse({'success': False, 'error': 'No index job for this project.'}, status=400)

    done, total = status['done'], status['total']
    elapsed = time.time() - status.get('start_time', time.time())
    remaining = ((elapsed / done) * (total - done)) if done > 0 and total > done else None
    return JsonResponse({'success': True, **status, 'elapsed': elapsed, 'remaining': remaining})


def add_reference_files_view(request):
    """Attach more reference file(s) to an existing project — the ongoing
    counterpart to the Upload page's initial attachment, so a project can
    accumulate as many reference files as the user wants over time."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    project_id = request.session.get('project_id')
    if not project_id:
        return JsonResponse({'success': False, 'error': 'No project in session.'}, status=400)

    uploaded = request.FILES.getlist('reference_files')
    if not uploaded:
        return JsonResponse({'success': False, 'error': 'No files provided.'}, status=400)

    project_dir = os.path.join(settings.MEDIA_ROOT, project_id)
    os.makedirs(project_dir, exist_ok=True)
    _save_reference_files(project_id, project_dir, uploaded)
    return JsonResponse({'success': True, 'files': list_reference_files(project_id)})


def remove_reference_file_view(request):
    """Detach one reference file from a project (and delete it from disk).
    Drops the existing index outright (see utils.remove_reference_file) —
    rebuilding is a deliberate next step, not automatic, since it costs
    real embedding time."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    project_id = request.session.get('project_id')
    filename   = request.POST.get('filename', '').strip()
    if not project_id or not filename:
        return JsonResponse({'success': False, 'error': 'project and filename are required.'}, status=400)

    if not remove_reference_file(project_id, filename):
        return JsonResponse({'success': False, 'error': 'No such reference file.'}, status=404)
    return JsonResponse({'success': True, 'files': list_reference_files(project_id)})


# ─── Tagging ─────────────────────────────────────────────────────────────────

def _describe_run(status, done, total, failed):
    """The one-line state the tagging page shows when no run is working."""
    status = str(status or '')
    if status == 'finished':
        line = f"Finished: {total} rows"
    elif status.startswith('error:'):
        line = f"Stopped by an error at row {done} of {total} ({status[6:].strip()})"
    elif status == 'error':
        line = f"Stopped by an error at row {done} of {total}"
    elif status == 'idle':
        line = f"Not started: {total} rows"
    else:
        line = f"Stopped at row {done} of {total}"
    if failed:
        line += f", {failed} cell{'' if failed == 1 else 's'} failed"
    return line


def _stored_run_state(project_id, csv_path, config_path, config_data, mode):
    """State of a project with no run in this process, read from its files."""
    total = len(read_csv_safe(csv_path))
    base, _ = os.path.splitext(csv_path)
    tagged_path = base + "_tagged.csv"
    project = get_project(project_id) if project_id else None
    status = str((project or {}).get('status') or 'idle')
    done, failed = 0, 0
    if os.path.exists(tagged_path):
        done = infer_resume_row(csv_path, config_data)
        if mode != 'image':
            try:
                failed = _count_empty_output_cells(
                    read_csv_safe(tagged_path, keep_default_na=False), config_path)
            except ValueError:
                failed = 0  # a damaged file: the run itself will report it
        if total and done >= total:
            status = 'finished'
        elif status == 'idle':
            status = 'stopped'
    elif status != 'error':
        status = 'idle'
    return _describe_run(status, done, total, failed)


def tagging_view(request):
    """Shows the project's run. Never starts one: see _start_run."""
    csv_path = request.session.get('csv_filepath')
    if not csv_path or not os.path.exists(csv_path):
        return redirect('upload_file')

    config_path  = request.session.get('config_filepath')
    project_id   = request.session.get('project_id')
    existing_key = request.session.get('tagging_session_key')
    mode         = _project_mode(request)
    config_data  = load_config_file(config_path) if config_path else []
    base, _      = os.path.splitext(csv_path)
    context = {
        'mode':        mode,
        'is_live':     False,
        'has_run':     False,   # is there progress to poll?
        'has_results': os.path.exists(base + "_tagged.csv"),
        'state_label': '',
    }
    if mode == 'image':
        context['run_info'] = summarize_image_run_settings(config_data, get_active_image_connection())

    # The session key may be stale (the process restarted) or belong to
    # another project, so it only counts when its run is for this one.
    ps = PROGRESS_STATUS.get(existing_key) if existing_key else None
    if ps and ps.get('project_id') != project_id:
        ps = None
    live_key = (existing_key if ps and is_live_status(ps.get('status'))
                else live_run_key(project_id))

    if live_key:
        # Possibly started from another tab or browser.
        request.session['tagging_session_key'] = live_key
        context.update(is_live=True, has_run=True)
    elif ps:
        context.update(has_run=True, state_label=_describe_run(
            ps.get('status'), ps.get('done', 0), ps.get('total', 0), ps.get('failed_cells', 0)))
    else:
        request.session.pop('tagging_session_key', None)
        if not config_data or _resolve_input_columns(request) is None:
            return redirect('define_columns')
        context['state_label'] = _stored_run_state(
            project_id, csv_path, config_path, config_data, mode)

    return render(request, 'tagging.html', context)


def start_tagging_view(request):
    """The Start / Resume button on the tagging page."""
    if request.method != 'POST':
        return redirect('tagging')
    return _start_and_show(request)


def tagging_image_status_view(request):
    """Live SD-server + disk status for the tagging page's status panel
    (image mode only) — polled independently of the progress endpoint since
    it hits the SD server and disk, and shouldn't slow down the 1s progress
    poll or run on every other page's sidebar."""
    health  = get_image_server_health()
    status  = get_image_server_status()
    disk    = get_disk_usage()
    metrics = get_image_server_metrics()
    gpu     = metrics.get('gpu', {})
    return JsonResponse({
        'loaded_model':      health.get('loaded_model') or '',
        'server_reachable':  bool(health),
        'server_state':      status.get('state', ''),
        'server_detail':     status.get('detail', ''),
        'server_since':      status.get('since'),
        'server_logs':       status.get('logs', []),
        'disk_free_human':   disk['free_human']   if disk else None,
        'disk_total_human':  disk['total_human']  if disk else None,
        'disk_percent_free': disk['percent_free'] if disk else None,
        'cpu_percent':       metrics.get('cpu_percent'),
        'ram_used_mb':       metrics.get('ram_used_mb'),
        'ram_total_mb':      metrics.get('ram_total_mb'),
        'ram_percent':       metrics.get('ram_percent'),
        'gpu_backend':       gpu.get('backend'),
        'gpu_device_name':   gpu.get('device_name'),
        'gpu_util_percent':  gpu.get('utilization_percent'),
        'vram_used_mb':      gpu.get('vram_used_mb'),
        'vram_total_mb':     gpu.get('vram_total_mb'),
        'gpu_temp_c':        gpu.get('temperature_c'),
    })


def tagging_llm_status_view(request):
    """Live Ollama-loaded-model + system status for the tagging page's status
    panel (text mode) — mirrors tagging_image_status_view. CPU/RAM/GPU numbers
    reuse the SD server's /metrics endpoint (the only live system-metrics
    source this app has), same as image mode shows."""
    session_key = request.session.get('tagging_session_key')
    progress    = PROGRESS_STATUS.get(session_key, {})

    status  = get_llm_server_status()
    models  = status.get('models', []) if status else []
    loaded  = models[0] if models else {}
    metrics = get_image_server_metrics()
    gpu     = metrics.get('gpu', {})

    return JsonResponse({
        'server_reachable':  bool(status),
        'loaded_model':      loaded.get('name') or loaded.get('model') or '',
        'model_size_mb':     round(loaded['size'] / (1024 * 1024))      if loaded.get('size')      else None,
        'model_vram_mb':     round(loaded['size_vram'] / (1024 * 1024)) if loaded.get('size_vram') else None,
        'prompt_tokens':     progress.get('prompt_tokens', 0),
        'completion_tokens': progress.get('completion_tokens', 0),
        'llm_time_sec':      progress.get('llm_time_sec', 0.0),
        'cpu_percent':       metrics.get('cpu_percent'),
        'ram_used_mb':       metrics.get('ram_used_mb'),
        'ram_total_mb':      metrics.get('ram_total_mb'),
        'ram_percent':       metrics.get('ram_percent'),
        'gpu_util_percent':  gpu.get('utilization_percent'),
        'vram_used_mb':      gpu.get('vram_used_mb'),
        'vram_total_mb':     gpu.get('vram_total_mb'),
        'gpu_temp_c':        gpu.get('temperature_c'),
    })


def stop_tagging_view(request):
    """Hard stop, as opposed to pause: cancels the run outright instead of
    just blocking between tags. Reuses the same CANCEL_FLAGS mechanism
    delete_project() uses to unstick a paused thread whose project got
    deleted — here it's the same idea, just user-initiated. Also asks the
    SD server to interrupt an in-flight generation (best-effort — see
    request_image_generation_cancel for what it can and can't stop)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required.'}, status=400)

    session_key = request.session.get('tagging_session_key')
    project_id  = request.session.get('project_id')
    if session_key and session_key in PROGRESS_STATUS:
        CANCEL_FLAGS[session_key] = True
        PAUSE_FLAGS[session_key] = False
        PROGRESS_STATUS[session_key]['status'] = 'stopping'
        if project_id:
            update_project(project_id, status='stopping')
        if _project_mode(request) == 'image':
            request_image_generation_cancel()

    return JsonResponse({'stopped': True})


def tagging_progress_view(request):
    session_key = request.session.get('tagging_session_key')
    if not session_key or session_key not in PROGRESS_STATUS:
        return JsonResponse({'error': 'No progress data found'}, status=400)

    progress_data = PROGRESS_STATUS[session_key]
    since         = int(request.GET.get('since', 0))
    # `since` and `log_total` count every entry of the run, not only the ones
    # still held. Both come from one copy, so they cannot disagree.
    live_logs     = list(progress_data.get("live_logs", []))
    log_total     = live_logs[-1]["seq"] if live_logs else 0
    new_logs      = [entry for entry in live_logs if entry["seq"] > since]

    run_connection = progress_data.get("connection") or {}
    tagged_file_path = cache.get(f"tagged_file_{session_key}")
    files_saved      = bool(tagged_file_path and os.path.exists(tagged_file_path))

    done      = progress_data["done"]
    total     = progress_data["total"]
    # A run that has ended took as long as it took, however late the page is
    # opened, and has no time remaining.
    live      = is_live_status(progress_data["status"])
    end       = time.time() if live else progress_data.get("last_update", time.time())
    elapsed   = end - progress_data.get("start_time", end)
    remaining = ((elapsed / done) * (total - done)) if live and done > 0 and total > done else None

    return JsonResponse({
        "done":        done,
        "total":       total,
        "status":      progress_data["status"],
        "host":        run_connection.get("host", ""),
        "model":       run_connection.get("model", ""),
        "paused":      PAUSE_FLAGS.get(session_key, False),
        "logs":        new_logs,
        "log_total":   log_total,
        "files_saved": files_saved,
        "elapsed":     elapsed,
        "remaining":   remaining,
        "prompt_tokens":     progress_data.get("prompt_tokens", 0),
        "completion_tokens": progress_data.get("completion_tokens", 0),
        "llm_time_sec":      progress_data.get("llm_time_sec", 0.0),
        "failed_cells":      progress_data.get("failed_cells", 0),
        "live_analytics":    _build_live_analytics(progress_data.get("column_stats", {})),
    })


# Categorical palette for the live-during-tagging analytics chart (dataviz
# skill's dark categorical order) — YES/NO/N-A still get the fixed status
# colors below for continuity with the post-run Analytics tab; any other
# low-cardinality label (0/1, A/B/C, …) is assigned the next unused slot in
# the order it's first seen.
_LIVE_ANALYTICS_PALETTE = ['#3987e5', '#008300', '#d55181', '#c98500', '#199e70', '#d95926', '#9085e9', '#e66767']


def _build_live_analytics(column_stats):
    """Cumulative categorical breakdown per output column, computed while a
    tagging run is still in progress. Only columns with fewer than 5 distinct
    answers so far are included — free-text columns blow past that within the
    first few rows and drop out on their own."""
    analytics = []
    for col, counts in column_stats.items():
        if not counts or len(counts) >= 5:
            continue
        total = sum(counts.values())
        segments = []
        palette_idx = 0
        for label, count in counts.items():
            color = _ANALYTICS_COLORS.get(label.upper())
            if not color:
                color = _LIVE_ANALYTICS_PALETTE[palette_idx % len(_LIVE_ANALYTICS_PALETTE)]
                palette_idx += 1
            segments.append({
                'label': label,
                'count': count,
                'pct':   round(count / total * 100, 1),
                'color': color,
            })
        analytics.append({'column': col, 'total': total, 'segments': segments})
    return analytics


def pause_tagging_view(request):
    session_key = request.session.get('tagging_session_key')
    if session_key:
        PAUSE_FLAGS[session_key] = True
    return JsonResponse({'paused': True})


def resume_tagging_view(request):
    session_key = request.session.get('tagging_session_key')
    if session_key:
        PAUSE_FLAGS[session_key] = False
    return JsonResponse({'paused': False})


# ─── Results ─────────────────────────────────────────────────────────────────

def results_view(request):
    session_key = request.session.get('tagging_session_key')
    csv_path    = request.session.get('csv_filepath')
    tagged_file = None
    if csv_path and os.path.exists(csv_path):
        base, _ = os.path.splitext(csv_path)
        if os.path.exists(base + "_tagged.csv"):
            tagged_file = base + "_tagged.csv"
    if not tagged_file and session_key:
        tagged_file = cache.get(f"tagged_file_{session_key}")

    if not tagged_file or not os.path.exists(tagged_file):
        if csv_path and os.path.exists(csv_path):
            return redirect('tagging')
        return redirect('upload_file')

    # The actions on this page find the file through the session key.
    if not session_key:
        session_key = str(uuid.uuid4())
        request.session['tagging_session_key'] = session_key
    cache.set(f"tagged_file_{session_key}", tagged_file, timeout=86400)

    # T01 review: keep_default_na=False — pandas' default missing-value
    # strings ('N/A', 'None', 'NA', 'null', 'nan') are answers in the tagged
    # file, not blanks; reading them as NaN would miscount failed cells and
    # blank the preview table. dtype=str: '007' is shown as written.
    df            = read_csv_safe(tagged_file, keep_default_na=False, dtype=str)
    table_columns = df.columns.tolist()
    mode          = _project_mode(request)
    review_state  = load_review_state(tagged_file) if mode == 'image' else {}
    review_filter = (request.GET.get('filter', 'all') or 'all') if mode == 'image' else 'all'

    # Build cells tagged with whether they point at a generated image, so the
    # template can render a thumbnail (+ grid picker / regenerate) instead of
    # a raw path.
    image_exts = ('.png', '.jpg', '.jpeg', '.webp')

    def build_row(row_index, row):
        cells = []
        row_matches = (review_filter == 'all')
        for col in table_columns:
            cell = row[col]
            if isinstance(cell, float) and pd.isna(cell):
                cells.append({'value': '', 'is_image': False, 'url': '', 'candidates_json': '[]',
                              'column': col, 'row_index': int(row_index), 'review': ''})
                continue
            sval   = str(cell)
            is_img = sval.lower().endswith(image_exts)
            is_err = sval.startswith('ERROR:')
            review = review_state.get(f"{row_index}:{col}", '') if (mode == 'image' and is_img) else ''
            candidates = list_image_candidates(tagged_file, row_index, col) if (mode == 'image' and (is_img or is_err)) else []
            if mode == 'image' and review_filter != 'all' and (is_img or is_err):
                if review_filter == 'error' and is_err:
                    row_matches = True
                elif review_filter == 'unreviewed' and is_img and not review:
                    row_matches = True
                elif review_filter in ('approved', 'rejected') and review == review_filter:
                    row_matches = True
            cells.append({
                'value':          sval,
                'is_image':       is_img,
                'is_image_error': is_err and mode == 'image',
                'url':            (settings.MEDIA_URL + sval) if is_img else '',
                'candidates_json': json.dumps(candidates),
                'column':         col,
                'row_index':      int(row_index),
                'review':         review,
            })
        return cells, row_matches

    table_rows = []
    if mode == 'image':
        MAX_ROWS = 50
        for row_index, row in df.iterrows():
            cells, matches = build_row(row_index, row)
            if matches:
                table_rows.append(cells)
            if len(table_rows) >= MAX_ROWS:
                break
        err_mask = df[table_columns].astype(str).apply(lambda col: col.str.startswith('ERROR:'))
        error_cell_count = int(err_mask.values.sum())
    else:
        for row_index, row in df.head(10).iterrows():
            cells, _ = build_row(row_index, row)
            table_rows.append(cells)
        error_cell_count = 0

    # T01: in text mode a failed call leaves its cell EMPTY (a failure is
    # never stored as a value), so the failed count is the number of cells
    # that are empty AND whose <col>_exp starts with FAILED: — exactly what
    # Retry failed refills. Image mode counts its own 'ERROR:' cells as
    # error_cell_count above.
    failed_cell_count = 0
    if mode != 'image':
        failed_cell_count = _count_empty_output_cells(df, request.session.get('config_filepath'))

    def _media_rel(p):
        return os.path.relpath(p, settings.MEDIA_ROOT).replace(os.sep, '/')

    tagged_file_url = settings.MEDIA_URL + _media_rel(tagged_file)

    return render(request, 'results.html', {
        "tagged_file_url":   tagged_file_url,
        "table_columns":     table_columns,
        "table_rows":        table_rows,
        "mode":              mode,
        "review_filter":     review_filter,
        "error_cell_count":  error_cell_count,
        "failed_cell_count": failed_cell_count,
        "total_rows":        len(df),
        "shown_rows":        len(table_rows),
        "analytics_columns": _build_yes_no_analytics(df, table_columns),
    })


def _count_empty_output_cells(df, config_path):
    """T01 review: how many (row, output-column) cells of a text-mode run are
    FAILED — a cell counts only when it is empty AND its <col>_exp starts with
    FAILED:. A failed call is never stored as a value, so a failed cell is
    empty; the Retry failed button refills exactly these. An empty cell whose
    explanation does not say FAILED: (e.g. rows a stopped run never reached)
    is not a failure."""
    if not config_path:
        return 0
    output_cols = [d['OutputColumn'] for d in load_config_file(config_path)]
    present = [c for c in output_cols if c in df.columns]
    count = 0
    for col in present:
        s = df[col]
        empty = s.isna() | (s.astype(str).str.strip() == '')
        exp_col = col + '_exp'
        if exp_col in df.columns:
            failed = df[exp_col].astype(str).str.startswith('FAILED:')
        else:
            failed = pd.Series(False, index=df.index)  # no explanation column
        count += int((empty & failed).sum())
    return count


# Categorical breakdown shown on the Results "Analytics" tab: any column
# (over the FULL tagged dataset, not just the preview rows) whose non-empty
# values are entirely YES/NO/N-A. Colors mirror the app's status palette so
# YES/NO read as affirmative/negative at a glance.
_ANALYTICS_CATEGORIES = ['YES', 'NO', 'N/A']
_ANALYTICS_COLORS = {'YES': '#0ca30c', 'NO': '#d03b3b', 'N/A': '#898781'}


def _build_yes_no_analytics(df, table_columns):
    analytics = []
    for col in table_columns:
        if col.endswith('_exp'):
            continue
        values = df[col].dropna().astype(str).str.strip().str.upper()
        values = values[values != '']
        values = values.replace({'NA': 'N/A'})
        if values.empty:
            continue
        uniques = set(values.unique())
        if not uniques <= set(_ANALYTICS_CATEGORIES) or not (uniques & {'YES', 'NO'}):
            continue

        total = len(values)
        segments = []
        for cat in _ANALYTICS_CATEGORIES:
            count = int((values == cat).sum())
            if count:
                segments.append({
                    'label': cat,
                    'count': count,
                    'pct':   round(count / total * 100, 1),
                    'color': _ANALYTICS_COLORS[cat],
                })
        analytics.append({'column': col, 'total': total, 'segments': segments})
    return analytics


def set_review_view(request):
    """Lightweight approve/reject — one click, no CSV write, sidecar JSON only."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    tagged_file, _config_path, _session_key, _project_id = _resolve_project_context(request)
    if not tagged_file:
        return JsonResponse({'success': False, 'error': 'No tagged file for this session.'}, status=400)

    try:
        row_index = int(request.POST.get('row_index'))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'row_index is required.'}, status=400)
    column = request.POST.get('column', '').strip()
    status = request.POST.get('status', '').strip()
    if not column:
        return JsonResponse({'success': False, 'error': 'column is required.'}, status=400)
    if status not in ('approved', 'rejected', ''):
        return JsonResponse({'success': False, 'error': 'status must be approved, rejected, or empty.'}, status=400)

    set_review_state(tagged_file, row_index, column, status)
    return JsonResponse({'success': True, 'status': status})


def bulk_retry_view(request):
    """Kick off a background job retrying every image cell holding an
    'ERROR: ...' value. Mirrors tagging_view's session_key + thread pattern."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    session_key = request.session.get('tagging_session_key')
    tagged_file = cache.get(f"tagged_file_{session_key}") if session_key else None
    if not tagged_file or not os.path.exists(tagged_file):
        return JsonResponse({'success': False, 'error': 'No tagged file for this session.'}, status=400)

    config_path = request.session.get('config_filepath')
    config_data = load_config_file(config_path) if config_path else []
    images_dir, images_rel = images_dir_for_tagged_path(tagged_file)
    os.makedirs(images_dir, exist_ok=True)

    job_key = str(uuid.uuid4())
    request.session['bulk_retry_job_key'] = job_key
    t = threading.Thread(
        target=bulk_retry_errors,
        args=(job_key, tagged_file, config_data, images_dir, images_rel),
        kwargs={'session_key': session_key, 'project_id': request.session.get('project_id')},
        daemon=True,
    )
    t.start()
    return JsonResponse({'success': True, 'job_key': job_key})


def bulk_retry_status_view(request):
    job_key = request.GET.get('job_key', '').strip() or request.session.get('bulk_retry_job_key', '')
    if not job_key or job_key not in BULK_RETRY_STATUS:
        return JsonResponse({'success': False, 'error': 'No such job.'}, status=400)
    return JsonResponse({'success': True, **BULK_RETRY_STATUS[job_key]})


def retry_failed_view(request):
    """T01: 'Retry failed' on the Results page (text mode) — fill only the
    empty cells of a run. A failed call is never stored as a value, so its
    cell (and any cell depending on it) is empty; the tagging loop resumed
    with start_row=0 loads the existing tagged output and skips every
    (row, column) that already has a value, so finished cells are never
    re-called. The user watches progress through the existing tagging
    progress endpoint."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    if _project_mode(request) == 'image':
        return JsonResponse({'success': False, 'error': 'Retry failed is for text-mode runs.'},
                            status=400)

    csv_path = request.session.get('csv_filepath')
    config_path = request.session.get('config_filepath')
    if not csv_path or not os.path.exists(csv_path):
        return JsonResponse({'success': False, 'error': 'No CSV loaded.'}, status=400)

    config_data = load_config_file(config_path) if config_path else []
    if not config_data:
        return JsonResponse({'success': False, 'error': 'No tag config saved for this project.'},
                            status=400)

    # T01 review finding 4: the input columns come from the project registry
    # (saved by define_columns_view), not from this browser's session — and
    # the unknown state is refused rather than guessed at.
    if _resolve_input_columns(request) is None:
        return JsonResponse({
            'success': False,
            'error': ('Input columns unknown for this project — open Define '
                      'Columns and save the column layout again.'),
        }, status=400)

    # start_row=0: the gaps can be anywhere, and finished cells are skipped.
    outcome, session_key = _start_run(request, start_row=0)
    if outcome == 'live':
        return JsonResponse({
            'success': False,
            'error': ('A run is already in progress for this project — wait for it '
                      'to finish (or stop it) before retrying failed cells.'),
        }, status=409)
    return JsonResponse({'success': True, 'session_key': session_key})


def regenerate_image_view(request):
    """'Retry' — re-run generation for one row/column. Fresh random seed by
    default; pass lock_seed=1 to reuse the seed behind the currently-shown
    candidate instead (for iterating on the prompt/settings without losing
    the composition)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    tagged_file, config_path, session_key, project_id = _resolve_project_context(request)
    if not tagged_file:
        return JsonResponse({'success': False, 'error': 'No tagged file for this session.'}, status=400)

    try:
        row_index = int(request.POST.get('row_index'))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'row_index is required.'}, status=400)
    out_col = request.POST.get('column', '').strip()
    if not out_col:
        return JsonResponse({'success': False, 'error': 'column is required.'}, status=400)
    lock_seed = request.POST.get('lock_seed', '').strip() == '1'

    config_data = load_config_file(config_path) if config_path else []
    images_dir, images_rel = images_dir_for_tagged_path(tagged_file)
    os.makedirs(images_dir, exist_ok=True)

    try:
        saved_rel, seed_used = regenerate_image_cell(
            tagged_file, config_data, row_index, out_col, images_dir, images_rel,
            session_key=session_key, project_id=project_id,
            lock_seed=lock_seed,
        )
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})

    return JsonResponse({
        'success':    True,
        'image_url':  settings.MEDIA_URL + saved_rel[0],
        'image_urls': [settings.MEDIA_URL + p for p in saved_rel],
        'seed_used':  seed_used,
    })


def select_image_view(request):
    """Grid picker — point a cell at a different already-generated candidate."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    tagged_file, _config_path, _session_key, _project_id = _resolve_project_context(request)
    if not tagged_file:
        return JsonResponse({'success': False, 'error': 'No tagged file for this session.'}, status=400)

    try:
        row_index = int(request.POST.get('row_index'))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'row_index is required.'}, status=400)
    out_col  = request.POST.get('column', '').strip()
    rel_path = request.POST.get('rel_path', '').strip()
    if not out_col or not rel_path:
        return JsonResponse({'success': False, 'error': 'column and rel_path are required.'}, status=400)

    try:
        select_image_candidate(tagged_file, row_index, out_col, rel_path)
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})
    return JsonResponse({'success': True})


# ─── Gallery ─────────────────────────────────────────────────────────────────

def _slug(name):
    return re.sub(r'[^A-Za-z0-9_-]+', '_', str(name)).strip('_') or 'project'


def gallery_view(request, project_id=None):
    """Per-project (project_id given) or cross-project (project_id=None)
    image gallery — resolved straight from projects.csv, independent of
    whatever session/project the user currently has open."""
    image_projects = [p for p in load_projects() if p.get('mode') == 'image']

    if project_id:
        current_project = next((p for p in image_projects if str(p['project_id']) == str(project_id)), None)
        if not current_project:
            return redirect('home')
        target_projects = [current_project]
    else:
        current_project = None
        project_filter = request.GET.get('project', '').strip()
        target_projects = (
            [p for p in image_projects if str(p['project_id']) == project_filter]
            if project_filter else image_projects
        )

    all_items = []
    for proj in target_projects:
        proj_items, _tagged, _dir, _rel = build_gallery_items(proj)
        all_items.extend(proj_items)

    error_count = sum(1 for it in all_items if it['is_error'])
    review_filter = request.GET.get('filter', 'all') or 'all'

    if review_filter == 'all':
        items = all_items
    else:
        def matches(it):
            if review_filter == 'error':
                return it['is_error']
            if review_filter == 'unreviewed':
                return it['is_image'] and not it['review']
            return it['is_image'] and it['review'] == review_filter
        items = [it for it in all_items if matches(it)]

    MAX_ITEMS = 300
    truncated = len(items) > MAX_ITEMS
    items = items[:MAX_ITEMS]

    return render(request, 'gallery.html', {
        'items':              items,
        'is_cross_project':   project_id is None,
        'project':            current_project,
        'projects_available': image_projects,
        'project_filter':     request.GET.get('project', ''),
        'review_filter':      review_filter,
        'error_count':        error_count,
        'total_items':        len(all_items),
        'shown_items':        len(items),
        'truncated':          truncated,
    })


def gallery_retry_view(request):
    """Multi-select 'retry' — regenerate an explicit set of (project, row,
    column) cells, possibly spanning several projects, reusing each cell's
    own config/prompt (via regenerate_image_cell)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    try:
        payload = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON body.'}, status=400)

    raw_items = payload.get('items') or []
    lock_seed = bool(payload.get('lock_seed'))
    if not raw_items:
        return JsonResponse({'success': False, 'error': 'No items selected.'}, status=400)

    by_project = {}
    for it in raw_items:
        pid = str(it.get('project_id', '')).strip()
        col = str(it.get('column', '')).strip()
        try:
            row_index = int(it.get('row_index'))
        except (TypeError, ValueError):
            continue
        if not pid or not col:
            continue
        by_project.setdefault(pid, []).append((row_index, col))

    groups = []
    for pid, targets in by_project.items():
        proj = get_project(pid)
        if not proj:
            continue
        tagged_file = tagged_path_for_project(proj)
        if not tagged_file or not os.path.exists(tagged_file):
            continue
        config_data = load_config_file(proj.get('config_path', ''))
        images_dir, images_rel = images_dir_for_tagged_path(tagged_file)
        os.makedirs(images_dir, exist_ok=True)
        groups.append({
            'tagged_path': tagged_file, 'config_data': config_data,
            'images_dir': images_dir, 'images_rel': images_rel,
            'session_key': proj.get('session_key') or None, 'project_id': pid,
            'targets': targets,
        })

    if not groups:
        return JsonResponse({'success': False, 'error': 'No valid items to retry.'}, status=400)

    job_key = str(uuid.uuid4())
    t = threading.Thread(
        target=bulk_retry_selected,
        args=(job_key, groups),
        kwargs={'lock_seed': lock_seed},
        daemon=True,
    )
    t.start()
    return JsonResponse({'success': True, 'job_key': job_key})


def gallery_retry_status_view(request):
    job_key = request.GET.get('job_key', '').strip()
    if not job_key or job_key not in BULK_RETRY_STATUS:
        return JsonResponse({'success': False, 'error': 'No such job.'}, status=400)
    return JsonResponse({'success': True, **BULK_RETRY_STATUS[job_key]})


def download_config_guide_view(request):
    """Static Markdown doc explaining ODT and the config-file schema —
    meant to be handed to a large LLM alongside a few sample data rows so
    it can design a tag config for the user's actual dataset."""
    markdown = load_config_guide_markdown()
    response = HttpResponse(markdown, content_type='text/markdown; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="ODT_Config_Guide.md"'
    return response


def gallery_zip_view(request):
    """GET ?project_id=<id> -> whole-project zip; GET with no project_id ->
    every image-mode project zipped, one subfolder each; POST {items: [...]}
    -> just the selected images, grouped by project."""
    selected_items = None
    if request.method == 'POST':
        try:
            payload = json.loads(request.body or '{}')
        except ValueError:
            payload = {}
        selected_items = payload.get('items')

    if selected_items:
        by_project = {}
        for it in selected_items:
            pid = str(it.get('project_id', '')).strip()
            rel = str(it.get('rel_path', '')).strip()
            if pid and rel:
                by_project.setdefault(pid, []).append(rel)
        entries = []
        for pid, rels in by_project.items():
            proj = get_project(pid)
            if proj:
                entries.append((proj, rels))
        if not entries:
            return JsonResponse({'success': False, 'error': 'No valid items selected.'}, status=400)
        fname = f"gallery_selected_{int(time.time())}.zip"
    else:
        project_id = request.GET.get('project_id', '').strip()
        if project_id:
            proj = get_project(project_id)
            if not proj:
                return JsonResponse({'success': False, 'error': 'No such project.'}, status=404)
            entries = [(proj, None)]
            fname = f"{_slug(proj.get('name') or project_id)}_images_{int(time.time())}.zip"
        else:
            projects = [p for p in load_projects() if p.get('mode') == 'image']
            entries = [(p, None) for p in projects]
            fname = f"gallery_all_{int(time.time())}.zip"

    zip_bytes = build_gallery_zip(entries)
    response = HttpResponse(zip_bytes, content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{fname}"'
    return response


# ─── Connection ──────────────────────────────────────────────────────────────

def connection_editor_view(request):
    if request.method == 'POST':
        host  = request.POST.get('host', '').strip()
        port  = request.POST.get('port', '').strip()
        model = request.POST.get('model', '').strip()
        embedding_model = request.POST.get('embedding_model', '').strip()
        if host and port and model:
            save_connection(host, port, model, embedding_model)
            return JsonResponse({'success': True, 'message': 'Connection saved.'})
        return JsonResponse({'success': False, 'message': 'Host, port, and model are all required.'}, status=400)

    connections   = load_connections()
    active        = get_active_connection()
    unique_models = list(dict.fromkeys(c['model'] for c in connections))
    unique_embedding_models = list(dict.fromkeys(
        c['embedding_model'] for c in connections if c.get('embedding_model')
    ))
    return render(request, 'connection.html', {
        'connections':   connections,
        'active':        active,
        'unique_models': unique_models,
        'unique_embedding_models': unique_embedding_models,
    })


def test_connection_view(request):
    import urllib.request
    import json as _json
    host = request.GET.get('host', '').strip()
    port = request.GET.get('port', '').strip()
    if not host or not port:
        return JsonResponse({'success': False, 'error': 'Host and port are required.'}, status=400)
    url = f"http://{host}:{port}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=4) as resp:
            data   = _json.loads(resp.read())
            models = [m['name'] for m in data.get('models', [])]
            return JsonResponse({'success': True, 'models': models})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


# ─── Connections & Models (LLM / Ollama catalog) ──────────────────────────────

def llm_capability_view(request):
    """This machine's detected VRAM/RAM plus free disk space where Ollama
    stores pulled models — see get_llm_host_capability's docstring for the
    local-vs-remote-Ollama caveat."""
    try:
        capability = get_llm_host_capability()
        disk = get_llm_disk_usage()
        return JsonResponse({'success': True, 'capability': capability, 'disk': disk})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def llm_models_view(request):
    try:
        return JsonResponse({'success': True, **get_llm_models()})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def llm_model_download_view(request):
    """Pulls a chat or embedding model via the active Ollama server's native
    /api/pull. size_bytes (optional, from the catalog entry the button was
    rendered for) drives both the disk-space guard below and the download's
    progress percentage — unknown for custom/uncataloged model ids, in which
    case the guard is skipped and progress falls back to per-layer status text."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)
    model_id = request.POST.get('model_id', '').strip()
    if not model_id:
        return JsonResponse({'success': False, 'error': 'model_id is required.'}, status=400)

    size_bytes = request.POST.get('size_bytes', '').strip()
    size_bytes = int(size_bytes) if size_bytes.isdigit() else None

    if size_bytes:
        disk = get_llm_disk_usage()
        if disk and disk['free_bytes'] < size_bytes * 1.05:
            return JsonResponse({
                'success': False,
                'error': (f"Not enough free disk space: this model needs ~{_human_bytes(size_bytes)}, "
                         f"only {disk['free_human']} free."),
            }, status=400)

    try:
        job_id = start_llm_model_download(model_id, size_bytes)
        return JsonResponse({'success': True, 'job_id': job_id})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def llm_model_download_status_view(request):
    job_id = request.GET.get('job_id', '').strip()
    if not job_id:
        return JsonResponse({'success': False, 'error': 'job_id is required.'}, status=400)
    try:
        return JsonResponse({'success': True, **llm_download_status(job_id)})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def llm_model_delete_view(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)
    model_id = request.POST.get('model_id', '').strip()
    if not model_id:
        return JsonResponse({'success': False, 'error': 'model_id is required.'}, status=400)
    try:
        delete_llm_model(model_id)
        return JsonResponse({'success': True})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


# ─── Image backend (Stable Diffusion server) ─────────────────────────────────

def image_backend_view(request):
    """GET: model catalog + capability UI. POST: save the SD server host/port."""
    if request.method == 'POST':
        host  = request.POST.get('host', '').strip()
        port  = request.POST.get('port', '').strip()
        model = request.POST.get('model', '').strip()
        if host and port:
            save_image_connection(host, port, model)
            return JsonResponse({'success': True, 'message': 'Image backend saved.'})
        return JsonResponse({'success': False, 'message': 'Host and port are required.'}, status=400)

    return render(request, 'image_backend.html', {
        'connections': load_image_connections(),
        'active':      get_active_image_connection(),
    })


def image_capability_view(request):
    try:
        return JsonResponse({'success': True, 'capability': get_image_capability()})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def image_models_view(request):
    try:
        return JsonResponse({'success': True, **get_image_models()})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def image_download_view(request):
    """Downloads a base model by default; pass kind=lora to download a LoRA
    instead (tracked separately server-side since both are plain HF repos)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)
    model_id = request.POST.get('model_id', '').strip()
    hf_token = request.POST.get('hf_token', '').strip() or None
    kind     = request.POST.get('kind', 'model').strip() or 'model'
    if not model_id:
        return JsonResponse({'success': False, 'error': 'model_id is required.'}, status=400)
    try:
        if kind == 'lora':
            result = start_image_lora_download(model_id, hf_token)
        else:
            result = start_image_download(model_id, hf_token)
        return JsonResponse({'success': True, **result})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def image_loras_view(request):
    try:
        return JsonResponse({'success': True, **get_image_loras()})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def image_download_status_view(request):
    job_id = request.GET.get('job_id', '').strip()
    if not job_id:
        return JsonResponse({'success': False, 'error': 'job_id is required.'}, status=400)
    try:
        return JsonResponse({'success': True, **image_download_status(job_id)})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def image_status_view(request):
    """Sidebar poll — active SD server + image-generation counters."""
    conn          = get_active_image_connection()
    request_count = cache.get(IMAGE_CACHE_KEYS["requests"], 0)
    total_time    = cache.get(IMAGE_CACHE_KEYS["total_time"], 0.0)
    return JsonResponse({
        "host":       conn.get('host', ''),
        "port":       conn.get('port', ''),
        "model":      conn.get('model', '') or '—',
        "requests":   request_count,
        "total_time": f"{total_time:.1f} sec",
        "status":     "Active" if request_count > 0 else "Idle",
    })


MAX_COMPARE_MODELS = 6


def compare_models_view(request):
    """Same prompt/settings, one image per selected model — side-by-side."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required.'}, status=400)

    prompt = request.POST.get('prompt', '').strip()
    if not prompt:
        return JsonResponse({'success': False, 'error': 'Prompt is required.'}, status=400)

    model_ids = [m.strip() for m in request.POST.getlist('model_ids') if m.strip()]
    if not model_ids:
        return JsonResponse({'success': False, 'error': 'Select at least one model.'}, status=400)
    if len(model_ids) > MAX_COMPARE_MODELS:
        return JsonResponse({'success': False,
                             'error': f'Compare at most {MAX_COMPARE_MODELS} models at a time.'}, status=400)

    params = {
        'negative_prompt': request.POST.get('negative_prompt', ''),
        'width':    request.POST.get('width', 512),
        'height':   request.POST.get('height', 512),
        'steps':    request.POST.get('steps', 30),
        'guidance': request.POST.get('guidance', 7.5),
        'seed':     request.POST.get('seed', -1),
    }
    results = compare_models_generate(prompt, params, model_ids)
    return JsonResponse({'success': True, 'results': results})
