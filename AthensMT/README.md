# OpenDataTagger v1

> This page is about **v1**, the Django app in this folder. **v2** replaces it: see the
> [front page](../readme.md). Run the commands on this page from the repository root.
>
> **v1 has no login:** anyone who can reach its port can use it. Keep it on your own computer, or use
> v2, which asks every visitor to sign in.

OpenDataTagger (Athena ODT) is an **AI-powered CSV tagging tool** built with Django. It lets users upload CSV files, configure tagging prompts, and process data row-by-row using a locally hosted LLM (via [Ollama](https://ollama.com)). Projects can also run in **image mode**, generating a Stable Diffusion image per row instead of a text tag. The application provides real-time progress updates, detailed logs, and downloadable results — all wrapped in a responsive UI powered by Tailwind CSS.

## Features

- **CSV Upload & Configuration:**
  Upload a CSV file along with an optional configuration file that pre-defines tagging prompts.

- **Custom Column Definition:**
  Select input columns and define output columns with custom AI prompt templates, per-tag conditions, and context chaining.

- **Background Tagging Process:**
  The tagging process runs in a background thread, allowing you to monitor progress in real time.

- **Real-Time Progress & Logging:**
  Get live updates and view detailed logs of AI responses (including the best answer and explanations) for each processed row.

- **Downloadable Results:**
  Once tagging is complete, preview and download both the tagged CSV file and the detailed logs.

- **Local LLM Integration:**
  Uses a locally hosted LLM via Ollama's OpenAI-compatible API. Host/port/model are managed from the **Connections & Models** page and remembered in `connections.csv`.

- **LLM Model Catalog:**
  The **Connections & Models** page also lists a curated catalog of chat and embedding models you can search, download (pulled straight through Ollama), and remove — each one flagged as fitting this machine's VRAM (fast), RAM only (slower, CPU fallback), or likely too large, alongside a live free-disk-space check before any download starts.

- **Image Generation Mode:**
  Run a project in **image** mode instead of text tagging — each output column generates a Stable Diffusion image per row via a companion [`sd_server`](../sd_server/README.md) process. Manage the connection, browse/download models and LoRAs, and compare models side-by-side from the **Image Backend** page.

- **Retrieval-Augmented Tagging:**
  Attach a bulk reference dataset (structured CSV or unstructured TXT/MD/PDF) to a text-mode project — e.g. a canonical nutrition table to check claimed values against, or a standards document too long to paste into a prompt. Any output tag can then be marked to retrieve the most relevant reference chunks per row and ground its answer in them, with the matched sources recorded alongside the tag for review. No extra service to run — embeddings go through the same local Ollama connection already configured for tagging.

- **Responsive UI:**
  Clean and responsive interface built with Tailwind CSS and featuring a sidebar for easy navigation.

## Prerequisites

- **Python 3.8+**
- **Django 5.0** (or later)
- **Pandas**
- **OpenAI Python Library**
- A local [Ollama](https://ollama.com) server (or any OpenAI-compatible endpoint) for text tagging — no fixed host/port is required, it's configured from the app's Connections & Models page.
- *(Optional, only for Image Generation Mode)* the companion `sd_server` process — see [Starting the Servers](#starting-the-servers) below.

## Installation

1. **Clone the repository:**

   ```bash
   git clone https://github.com/yourusername/ictashik-opendatatagger.git
   cd ictashik-opendatatagger
   ```

2. **Create a virtual environment & activate it:**

   ```bash
   python3 -m venv venv
   source venv/bin/activate  # Windows: venv\Scripts\activate
   ```

3. **Install dependencies:**

   ```bash
   pip install -r AthensMT/requirements.txt
   ```

   (The repo-root `requirements.txt` is only a pointer to this file, not a
   dependency list of its own.)

4. **Apply migrations:**

   ```bash
   python AthensMT/manage.py migrate
   ```

5. **Start the servers** — see [Starting the Servers](#starting-the-servers) below.

6. **Access the application:**
   Open your browser and navigate to `http://localhost:8000/ODT/`.

## Starting the Servers

### Django app

Native:

```bash
python AthensMT/manage.py runserver
```

Docker:

```bash
docker compose -f docker-compose.app.yml up --build
```

### Stable Diffusion image server (optional, for Image Generation Mode)

Only needed if you plan to run a project in **image** mode. Install its dependencies where the GPU lives (your Mac, or a LAN GPU box) — the Django app never installs `torch`/`diffusers`. See [`sd_server/README.md`](../sd_server/README.md) for CUDA-specific torch builds.

Native:

```bash
cd sd_server
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py --port 7860
```

Docker:

```bash
docker compose -f docker-compose.server.yml up --build
```

> Apple Silicon note: Docker Desktop's Linux VM can't pass through the `mps` GPU, so the containerized server falls back to CPU (slow). Run it natively on Mac instead.

### Both together (Docker)

```bash
docker compose up --build
```

Starts the app and `sd_server` on one Docker network. In the app's **Image Backend** page, set the host to `sd_server` and the port to `7860`.

## Usage

1. **Upload CSV File:**
   - Navigate to the Upload CSV page.
   - Upload your main CSV file and, optionally, a configuration CSV file.
   - Choose the project mode — **Text** (LLM tagging) or **Image** (Stable Diffusion generation).
   - Click Upload & Continue.

2. **Define Columns & Prompts:**
   - On the Define Input & Output Columns page, select the input columns from your CSV.
   - Define one or more output columns and specify corresponding prompt templates.
   - Click Save & Continue.

3. **Tagging / Generation Process:**
   - The process starts in the background.
   - Monitor real-time progress and view detailed logs on the Tagging page.

4. **View & Download Results:**
   - Once processing is complete, navigate to the Results page.
   - Preview the tagged CSV (or generated images) and download the output files.

### Image Generation Mode

1. Start the [SD server](#stable-diffusion-image-server-optional-for-image-generation-mode).
2. Open **Image Backend** in the sidebar and point it at the server's host/port (defaults to `localhost:7860`).
3. Browse the model catalog, download a model (and optionally LoRAs), and set one active.
4. Use **Compare Models** to generate the same prompt across several models side-by-side before committing to one for the full run.
5. Upload a CSV in **Image** mode and define output columns as image-generation prompts, same as text tagging.

### Retrieval-Augmented Tagging

For **Text** mode projects that need to cross-check rows against bulk reference data — structured (a canonical values table) or unstructured (a spec/standards document) — rather than fit it all into a prompt.

1. In **Connections & Models**, set an **Embedding Model** alongside the usual chat model — Ollama serves both from the same host/port, so there's nothing new to install or run. Prefer a dedicated embedding model like `nomic-embed-text` (274MB) over reusing a chat model: on a stress test against a real 4274-row dataset, a chat model repurposed for embeddings ran ~7x slower and clustered matches by shared boilerplate text rather than the actual distinguishing content, while `nomic-embed-text` correctly ranked the right match first. A chat-only model (no embedding support at all) fails the index build with a clear error rather than silently producing bad results.
2. On **Upload** (or later, from **Define Columns**), attach as many **Reference Dataset** files as you like — any mix of `.csv` (structured rows) and `.txt`/`.md`/`.pdf` (prose). Each file gets a type badge, size, and (once indexed) chunk count, with its own **Remove** button.
3. On **Define Columns**, the Reference Data card shows a live chunk-count preview before you build, and click **Build Index** once — every attached file is chunked (one chunk per CSV row, or windowed paragraphs for text/PDF) and embedded into one combined index, with a progress bar and an estimated-time-remaining readout while it runs.
4. Check **Ground with reference data** on any output tag and set how many matches (Top-K) to retrieve. At tagging time, the closest reference chunks for that row (from any attached file) are appended to the prompt as a "Reference Data" block, and the matched sources — labeled with their originating filename — are recorded in a `<column>_sources` column for review.

## Project Structure

```
OpenDataTagger/
├── docker-compose.yml           # app + sd_server together
├── docker-compose.app.yml       # Django app only
├── docker-compose.server.yml    # sd_server only
├── sd_server/                   # Stable Diffusion HTTP server (see its own README)
│   ├── Dockerfile
│   ├── app.py
│   ├── capability.py
│   ├── downloader.py
│   ├── models.py
│   ├── catalog.json
│   └── lora_catalog.json
└── AthensMT/
    ├── Dockerfile
    ├── requirements.txt
    ├── manage.py
    ├── db.sqlite3                # Django sessions only (not in git, created when missing)
    ├── projects.csv               # project registry (not in git, created when missing)
    ├── connections.csv            # Ollama connection history
    ├── image_connections.csv      # SD server connection history
    ├── rag_projects.json          # retrieval: reference files + index state per project
    ├── stats.csv                  # per-call token/latency log (not in git, created when missing)
    ├── media/                     # uploads, tagged output, generated images
    ├── AthensMT/
    │   ├── __init__.py
    │   ├── asgi.py
    │   ├── settings.py
    │   ├── urls.py
    │   └── wsgi.py
    └── tagger_app/
        ├── __init__.py
        ├── admin.py
        ├── apps.py
        ├── forms.py
        ├── models.py
        ├── tests.py
        ├── urls.py
        ├── utils.py
        ├── views.py
        ├── migrations/
        └── templates/
            ├── base.html
            ├── home.html
            ├── upload.html
            ├── define_columns.html
            ├── tagging.html
            ├── results.html
            ├── connection.html
            └── image_backend.html
```

## Configuration

- **Server settings (environment):**
  Security-relevant settings are read from the environment (`AthensMT/AthensMT/settings.py`):
  - `ODT_SECRET_KEY` — Django's secret key. If unset, a random key is generated once into `AthensMT/.secret_key` (gitignored, mode 0600). Never commit either.
  - `ODT_DEBUG` — set to `1` to turn Django debug mode on. Default: off.
  - `ODT_ALLOWED_HOSTS` — comma-separated host names/addresses this server answers for. Default: `localhost,127.0.0.1`. Set this before exposing the server beyond the local machine.
  - `ODT_TRUSTED_ORIGINS` — comma-separated origins trusted for CSRF checks (e.g. when a reverse proxy serves HTTPS). Default: empty.
  - `ODT_LLM_REASONING_EFFORT` — the `reasoning_effort` sent with every text-tagging call. Default: `none`, which stops thinking models writing hidden reasoning before each answer. Set it to `low`, `medium` or `high` to let them think, or to an empty value to send nothing (the model server's own behaviour). A server that rejects the field is asked again without it.

  **Native runs** read an optional `.env` file at the repository root: `settings.py` parses it itself (no extra dependency), and real environment variables win over `.env` values.

  **Docker runs** never see that file — only `./AthensMT` is mounted into the app container (at `/app`), so the repository root is not in it. The two compose files that run the app (`docker-compose.yml` and `docker-compose.app.yml`) pass the `ODT_*` variables above through to the container, and Docker Compose interpolates `${ODT_*}` from the root `.env` or your shell environment — so a root `.env` configures Docker runs too. The compose file defaults (`ODT_ALLOWED_HOSTS` = `localhost,127.0.0.1`) also cover an explicitly empty value: an empty `ODT_ALLOWED_HOSTS` would allow *no* host at all. (`docker-compose.server.yml` runs only the SD server, which uses none of these.)

  Everything else (SD server default, database, caches, …) still lives in `AthensMT/AthensMT/settings.py`.

- **Media Files:**
  Uploaded CSVs and generated outputs (tagged CSV, logs, and generated images) are stored under `AthensMT/media/`.

- **LLM Integration:**
  Text tagging talks to Ollama via `tagger_app/utils.py`, using the most-recently-used entry in `connections.csv`. Manage this from the Connections & Models page — there's no env var to set. Until a connection is saved there, the app uses `localhost:11434`; inside Docker, save `host.docker.internal` to reach Ollama on the host.

- **LLM Model Catalog:**
  The curated chat/embedding model list lives in `tagger_app/llm_catalog.json` (mirrors `sd_server/catalog.json`'s shape — id, approximate size, VRAM need). Downloads go straight through Ollama's native `/api/pull`/`/api/delete`, no extra service. VRAM/RAM capability is detected on the machine running ODT itself (no `torch` dependency — `platform`/`sysctl`/`nvidia-smi`), and free disk space is checked against `OLLAMA_MODELS` (or `~/.ollama/models`) before a download starts; both are best-effort if Ollama runs on a different host, since its API has no way to report a remote box's hardware.

- **Image Backend Integration:**
  Image generation talks to `sd_server` via `tagger_app/utils.py`, using the most-recently-used entry in `image_connections.csv` (falls back to `SD_SERVER_DEFAULT` in `settings.py`). Manage this from the Image Backend page.

- **Retrieval Integration:**
  Grounding text tags against reference data reuses the active `connections.csv` entry's `embedding_model` field — no separate connection to configure. Which projects use retrieval, and every reference file they've attached (filename, type, size, chunk count), is tracked in `rag_projects.json` — kept separate from `projects.csv` so mode-agnostic project data stays untouched. A built index lives at `media/<project_id>/reference_index/` (`vectors.npy`, `meta.jsonl`, `manifest.json`) combining every attached file; changing the embedding model, or adding/removing a reference file, marks it stale until rebuilt.

- **Caching:**
  Django's `LocMemCache` tracks real-time LLM/image-generation usage statistics and tagging progress. It's in-memory only and resets on server restart.

## Contributing

Contributions are welcome! Please open issues or submit pull requests for improvements or bug fixes.

## License

Apache-2.0: see [LICENSE](../LICENSE).

## Acknowledgments

- Django
- Tailwind CSS
- OpenAI Python library
- HuggingFace `diffusers`
- Ollama
- Special thanks to all contributors and the open source community.
