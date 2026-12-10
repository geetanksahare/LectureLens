<div align="center">

<img src="frontend/public/logo.png" alt="LectureLens logo" width="96" />

# LectureLens

**An AI-powered study companion that turns any lecture video into transcripts, subtitles, dual-level summaries, a glossary, graded quizzes and a grounded Q&A assistant.**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-5-646CFF?logo=vite&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?logo=tailwindcss&logoColor=white)
![Supabase](https://img.shields.io/badge/Supabase-Postgres%20%7C%20Auth%20%7C%20Storage-3FCF8E?logo=supabase&logoColor=white)
![Groq](https://img.shields.io/badge/LLM-Groq%20gpt--oss--20b-F55036)

</div>

---

## Table of Contents

1. [Overview](#overview)
2. [Key Features](#key-features)
3. [System Architecture](#system-architecture)
4. [Processing Pipeline](#processing-pipeline)
5. [Lecture Companion (RAG)](#lecture-companion-rag)
6. [Quiz and Weak-Area Detection](#quiz-and-weak-area-detection)
7. [Smart Deduplication](#smart-deduplication)
8. [Tech Stack](#tech-stack)
9. [Project Structure](#project-structure)
10. [Data Model](#data-model)
11. [API Reference](#api-reference)
12. [Getting Started](#getting-started)
13. [Configuration](#configuration)
14. [Experiments and Evaluation](#experiments-and-evaluation)
15. [Design Decisions](#design-decisions)
16. [Roadmap](#roadmap)
17. [Contributors](#contributors)
18. [License](#license)

---

## Overview

Students spend hours rewatching lectures to find a single explanation, decode unfamiliar terminology or check whether they actually understood a topic. **LectureLens** automates that work. A student uploads a lecture video, selects the study materials they want, and the platform runs an end-to-end AI pipeline that produces:

- a timestamped transcript and downloadable `.srt` / `.vtt` subtitles,
- a **technical** summary and a **simplified** plain-English summary for each section,
- an automatically extracted, timestamped **glossary**,
- a **quiz** of MCQs and short-answer questions with AI grading and weak-area feedback,
- a **Lecture Companion** chatbot that answers questions grounded in the lecture transcript and cites the exact timestamps it used.

Transcription runs locally with `faster-whisper`, language generation is handled by the Groq API, and user data, authentication and generated files are managed through Supabase, with raw video stored in Backblaze B2.

---

## Key Features

| Feature | Description |
|---|---|
| **Automatic transcription** | FFmpeg extracts a 16 kHz mono audio track, which is split into 10-minute segments and transcribed by `faster-whisper` into timestamped segments. Runs on GPU (CUDA, float16) and falls back to CPU (int8) automatically. |
| **Subtitle generation** | Converts transcript segments into standards-compliant SRT and WebVTT caption files. |
| **Dual-mode summarization** | Each section gets a 3-5 sentence technical summary that preserves terminology, plus a sub-120-word simplified explanation with an analogy for first-year students. |
| **Auto glossary** | Detects jargon in each section and produces one-line definitions linked to the timestamp where the term appears. |
| **Quiz generator** | Generates MCQs (four options, one correct, with explanation) and short-answer questions with model answers. Short answers are spread evenly across the whole lecture. |
| **AI grading and weak areas** | MCQs are auto-marked; short answers are graded by the LLM against the model answer. Every incorrect response is returned with the lecture timestamp to revisit. |
| **Lecture Companion (RAG)** | Ask free-form questions. Answers are retrieved from the lecture with vector search, cited with timestamps, and clearly labelled when they come from general knowledge instead. |
| **Selectable outputs** | Users choose exactly which outputs to generate, so the pipeline only spends compute and tokens on what was requested. |
| **Live progress tracking** | The backend writes real progress checkpoints (percentage and stage) that the frontend polls and displays. |
| **Content-hash deduplication** | Re-uploads of an identical video return existing results instantly, including across different users, without duplicating storage. |
| **Secure multi-user accounts** | Supabase Auth (email and password) with JWT-protected API routes and row-level security on every table. |
| **Modern interface** | React and Tailwind single-page app with a dashboard, lecture history, tabbed lecture view, upload progress with cancellation and light/dark themes. |

---

## System Architecture

```mermaid
flowchart LR
    U["Student<br/>(Browser)"] --> FE["React + Vite Frontend<br/>port 3000"]

    FE -- "Sign up / Sign in" --> AUTH["Supabase Auth"]
    FE -- "REST + Bearer JWT<br/>(/api proxy)" --> API["FastAPI Backend<br/>port 8000"]

    API -- "Verify token" --> AUTH
    API -- "Raw video" --> B2[("Backblaze B2<br/>S3-compatible")]
    API -- "Rows + pgvector search" --> DB[("Supabase Postgres")]
    API -- "Generated JSON / SRT / VTT" --> ST[("Supabase Storage<br/>'outputs' bucket")]

    subgraph Worker["Background Processing (FastAPI BackgroundTasks)"]
        direction TB
        FF["FFmpeg<br/>audio extraction"] --> WH["faster-whisper<br/>transcription"]
        WH --> EMB["all-MiniLM-L6-v2<br/>embeddings"]
        WH --> LLM["Groq LLM<br/>openai/gpt-oss-20b"]
    end

    API --> Worker
    Worker --> DB
    Worker --> ST
```

The system follows a clear separation of concerns:

- **Frontend** handles authentication, uploads with progress and cancellation, status polling and rendering of every output.
- **API layer** (`backend/api/routes`) validates requests, authenticates users and enqueues work.
- **Service layer** (`backend/api/services`) wraps each pipeline stage behind a small, testable interface.
- **Core modules** (`audio_extraction`, `transcription`, `subtitle_generation`, `summarization`, `quiz_generation`) contain the domain logic and can also be used independently of the API.

---

## Processing Pipeline

When a video is uploaded, the request returns immediately with a `lecture_id` and status `queued`. The heavy work runs in a background task that reports its progress to the database at each stage.

```mermaid
sequenceDiagram
    autonumber
    participant FE as Frontend
    participant API as FastAPI
    participant B2 as Backblaze B2
    participant BG as Background Job
    participant DB as Supabase DB
    participant ST as Supabase Storage

    FE->>API: POST /lectures (video, requested_outputs)
    API->>API: Validate type and size, compute SHA-256
    API->>B2: Upload video
    API->>DB: Insert lecture (status = queued)
    API-->>FE: lecture_id
    API->>BG: Start process_lecture()

    BG->>B2: Download video (5%)
    BG->>BG: FFmpeg to 16 kHz mono WAV (15%)
    BG->>BG: faster-whisper transcription (30%)
    BG->>DB: Save full transcript
    BG->>DB: Store RAG chunk embeddings
    BG->>ST: Transcript JSON, SRT, VTT (60-70%)
    BG->>BG: One combined LLM call per chunk (85%)
    BG->>ST: summary.json, glossary.json, quiz.json
    BG->>DB: status = done, progress = 100%

    loop Every few seconds
        FE->>API: GET /lectures/{id}
        API-->>FE: progress_pct, progress_stage, outputs
    end
```

### Pipeline stages

| Stage | Module | Output |
|---|---|---|
| 1. Audio extraction | `audio_extraction/audio_extractor.py` | Mono 16 kHz WAV via FFmpeg |
| 2. Transcription | `transcription/transcriber.py` | Timestamped segments (10-minute audio windows, offsets merged) |
| 3. Embedding | `api/services/rag_service.py` | ~120-word overlapping chunks stored as 384-d vectors |
| 4. Subtitles | `subtitle_generation/subtitle_generator.py` | `lecture.srt`, `lecture.vtt` |
| 5. Content generation | `summarization/summarizer.py` | Technical summary, simple summary, glossary and (optionally) quiz per ~1000-word chunk |
| 6. Quiz assembly | `quiz_generation/quiz_generator.py` | `quiz.json` with timestamped MCQs and evenly sampled short answers |

### Two chunking strategies

LectureLens deliberately uses two different chunk sizes because the two consumers have opposite needs:

```mermaid
flowchart TB
    T["Timestamped transcript segments"] --> A["Generation chunks<br/>~1000 words"]
    T --> B["Retrieval chunks<br/>~120 words, 1-segment overlap"]
    A --> A1["Enough context for coherent<br/>summaries and quiz questions,<br/>with few LLM calls"]
    B --> B1["Precise semantic matches<br/>and tight timestamps<br/>for the chatbot"]
```

### Combined generation call

Instead of making five separate LLM calls per chunk (technical summary, simple summary, glossary, MCQs, short answers), LectureLens issues **one structured call** that returns a single JSON object containing everything that was requested. This reduces token usage by roughly two thirds and latency substantially (see [Experiments and Evaluation](#experiments-and-evaluation)). Malformed responses are handled gracefully, and rate limits are retried with exponential backoff, while daily quota errors fail fast.

---

## Lecture Companion (RAG)

The Lecture Companion answers questions using Retrieval-Augmented Generation so that responses stay faithful to what was actually taught.

```mermaid
flowchart TD
    Q["Student question"] --> E["Embed question<br/>all-MiniLM-L6-v2"]
    E --> S["pgvector similarity search<br/>match_transcript_chunks (top-k = 5)"]
    S --> C{"Best similarity<br/>>= threshold (0.25)?"}
    C -- "No" --> F["Fallback"]
    C -- "Yes" --> G["Grounded prompt<br/>with retrieved chunks"]
    G --> V{"Model replies<br/>NOT_COVERED?"}
    V -- "Yes" --> F
    V -- "No" --> R1["Answer + source: lecture<br/>+ supporting timestamps"]
    F --> GK{"General fallback<br/>enabled?"}
    GK -- "Yes" --> R2["Answer + source: general_knowledge"]
    GK -- "No" --> R3["'This isn't covered in the lecture.'<br/>source: not_covered"]
```

Every answer carries a `source` field, so the interface can tell the student whether an answer came from the lecture itself or from general knowledge. This two-stage guard (a similarity threshold followed by an explicit `NOT_COVERED` check by the model) reduces hallucinated "lecture" answers.

---

## Quiz and Weak-Area Detection

```mermaid
flowchart LR
    A["Student chooses<br/>number of questions"] --> B["Answers MCQs and<br/>short-answer questions"]
    B --> C["POST /quiz/{id}/submit"]
    C --> D["MCQs: exact match<br/>against correct option"]
    C --> E["Short answers:<br/>LLM grading vs model answer"]
    D --> F["Score + per-question<br/>results and feedback"]
    E --> F
    F --> G["Weak areas:<br/>each wrong answer linked<br/>to its lecture timestamp"]
    F --> H[("quiz_results table")]
```

Each question inherits the start timestamp of the chunk it was generated from, so a wrong answer points the student directly to the part of the lecture they should rewatch.

---

## Smart Deduplication

Every upload is fingerprinted with a SHA-256 hash of its content before any expensive work starts.

```mermaid
flowchart TD
    U["Upload received"] --> H["Compute SHA-256"]
    H --> S{"Same user already<br/>processed this file?"}
    S -- "Yes" --> R1["Return existing lecture instantly"]
    S -- "No" --> O{"Another user already<br/>processed this file?"}
    O -- "Yes" --> R2["Create new lecture record that<br/>points to the shared video and outputs<br/>(no reprocessing, no extra storage)"]
    O -- "No" --> P["Upload to B2 and queue<br/>full processing pipeline"]
```

This saves transcription time, LLM tokens and storage, and makes popular lectures available to new users immediately.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite 5, React Router 6, Tailwind CSS 4 |
| Backend | Python, FastAPI, Uvicorn, Pydantic |
| Speech-to-text | faster-whisper (`base` model, CUDA float16 with CPU int8 fallback) |
| Media processing | FFmpeg, ffprobe |
| Large language model | Groq API, `openai/gpt-oss-20b` |
| Embeddings | sentence-transformers, `all-MiniLM-L6-v2` (384 dimensions, normalized) |
| Vector search | PostgreSQL `pgvector` on Supabase |
| Database | Supabase Postgres with row-level security |
| Authentication | Supabase Auth (email and password, JWT) |
| File storage | Backblaze B2 for videos (via `boto3`), Supabase Storage for generated outputs |

---

## Project Structure

```text
LectureLens/
├── backend/
│   ├── api/
│   │   ├── main.py                    # FastAPI app, CORS, router registration
│   │   ├── config.py                  # Supabase environment configuration
│   │   ├── deps.py                    # JWT verification dependency with retry logic
│   │   ├── supabase_client.py         # Service-role Supabase client
│   │   ├── storage.py                 # Backblaze B2 and Supabase Storage helpers
│   │   ├── job_processor.py           # Background pipeline orchestrator
│   │   ├── routes/
│   │   │   ├── health.py              # /health, /whoami
│   │   │   ├── jobs.py                # POST /lectures (upload and deduplication)
│   │   │   ├── lectures.py            # GET /lectures, GET /lectures/{id}
│   │   │   ├── quiz.py                # POST /quiz/{id}/submit
│   │   │   └── chatbot.py             # POST /lectures/{id}/ask
│   │   └── services/                  # Thin wrappers around each pipeline stage
│   │       ├── audio_service.py
│   │       ├── transcription_service.py
│   │       ├── subtitle_service.py
│   │       ├── summary_service.py
│   │       ├── quiz_service.py
│   │       ├── quiz_grading_service.py
│   │       ├── embedding_service.py
│   │       └── rag_service.py
│   ├── audio_extraction/              # FFmpeg extraction and audio splitting
│   ├── transcription/                 # faster-whisper transcription
│   ├── subtitle_generation/           # SRT / VTT generation
│   ├── summarization/                 # Chunking and combined LLM generation
│   ├── quiz_generation/               # Quiz assembly and short-answer grading
│   ├── utils/
│   │   ├── config.py                  # Model, Whisper, chunking and B2 settings
│   │   └── prompts.py                 # All LLM prompt templates
│   ├── supabase/schema.sql            # Database schema and RLS policies
│   ├── chunk_ablation.py              # Chunk-size experiment script
│   ├── generation_ablation.py         # Combined vs separate call experiment
│   ├── reembed_all.py / reembed_one.py# Rebuild RAG embeddings
│   ├── view_timings.py                # Inspect per-stage pipeline timings
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── pages/                     # Auth, Dashboard, ProcessLecture, History,
│   │   │                              # LectureDetail, PickLecture
│   │   ├── components/                # Shell, Logo, Reveal, FeatureIcon
│   │   ├── lib/                       # api.js, supabase.js, AuthContext, ThemeContext
│   │   ├── App.jsx
│   │   └── main.jsx
│   ├── vite.config.js                 # Dev server on :3000, /api proxy to :8000
│   └── package.json
├── env.example
└── README.md
```

---

## Data Model

```mermaid
erDiagram
    PROFILES ||--o{ LECTURES : owns
    LECTURES ||--o{ JOB_OUTPUTS : produces
    LECTURES ||--o{ TRANSCRIPT_EMBEDDINGS : "indexed as"
    LECTURES ||--o{ QUIZ_RESULTS : "attempted in"

    PROFILES {
        uuid id PK
        text username
        timestamptz created_at
    }
    LECTURES {
        uuid id PK
        uuid user_id FK
        text filename
        text video_storage_path
        text full_transcript
        text_array requested_outputs
        text status
        text content_hash
        int progress_pct
        text progress_stage
        numeric processing_seconds
        text error_message
        timestamptz processed_at
    }
    JOB_OUTPUTS {
        uuid id PK
        uuid lecture_id FK
        text output_type
        text storage_path
        text content
    }
    TRANSCRIPT_EMBEDDINGS {
        uuid id PK
        uuid lecture_id FK
        text chunk_text
        numeric chunk_start
        numeric chunk_end
        vector embedding
    }
    QUIZ_RESULTS {
        uuid id PK
        uuid lecture_id FK
        int score
        int total_questions
        timestamptz taken_at
    }
```

Lecture status moves through `queued` → `processing` → `done`, or `failed` with an `error_message`.

---

## API Reference

All endpoints except `/` and `/health` require an `Authorization: Bearer <supabase_access_token>` header. In development the frontend reaches the API through the Vite proxy at `/api`.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Liveness message |
| `GET` | `/health` | API status and Supabase connectivity |
| `GET` | `/whoami` | Returns the authenticated user ID |
| `POST` | `/lectures` | Upload a video (`multipart/form-data`: `file`, `requested_outputs`) |
| `GET` | `/lectures` | List the current user's lectures |
| `GET` | `/lectures/{lecture_id}` | Status, progress and signed URLs for generated outputs |
| `POST` | `/quiz/{lecture_id}/submit` | Grade a quiz attempt and return weak areas |
| `POST` | `/lectures/{lecture_id}/ask` | Ask the Lecture Companion a question |

`requested_outputs` is a comma-separated list of any of: `transcript`, `subtitles`, `summary`, `glossary`, `quiz`.

<details>
<summary><strong>Example: upload a lecture</strong></summary>

```bash
curl -X POST http://localhost:8000/lectures \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@lecture.mp4;type=video/mp4" \
  -F "requested_outputs=transcript,subtitles,summary,glossary,quiz"
```

```json
{
  "lecture_id": "6557e303-3361-...",
  "status": "queued",
  "message": "Lecture uploaded and queued for processing."
}
```
</details>

<details>
<summary><strong>Example: ask the Lecture Companion</strong></summary>

```bash
curl -X POST http://localhost:8000/lectures/$LECTURE_ID/ask \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"question": "What is the difference between a process and a thread?"}'
```

```json
{
  "lecture_id": "6557e303-3361-...",
  "question": "What is the difference between a process and a thread?",
  "answer": "...",
  "source": "lecture",
  "timestamps": [{ "start": 312.4, "end": 355.0 }]
}
```
</details>

<details>
<summary><strong>Example: submit a quiz</strong></summary>

```json
POST /quiz/{lecture_id}/submit
{
  "mcq_answers":   { "Which scheduling algorithm ...?": "B" },
  "short_answers": { "Explain why ...?": "Because ..." },
  "selected_questions": null
}
```

The response contains `score`, `total_questions`, per-question `results` and a `weak_areas` list with timestamps.
</details>

Interactive documentation is available at `http://localhost:8000/docs` while the backend is running.

---

## Getting Started

### Prerequisites

- Python 3.10 or newer
- Node.js 18 or newer and npm
- FFmpeg (including `ffprobe`) on your `PATH`
- A [Supabase](https://supabase.com) project
- A [Backblaze B2](https://www.backblaze.com/cloud-storage) bucket and application key
- A [Groq](https://console.groq.com) API key
- Optional: an NVIDIA GPU with CUDA for faster transcription

### 1. Clone the repository

```bash
git clone https://github.com/geetanksahare/LectureLens.git
cd LectureLens
```

### 2. Install FFmpeg

```bash
# Windows (Chocolatey)
choco install ffmpeg

# macOS (Homebrew)
brew install ffmpeg

# Ubuntu / Debian
sudo apt update && sudo apt install ffmpeg
```

### 3. Set up the backend

```bash
cd backend
python -m venv venv

# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
pip install boto3 sentence-transformers
```

### 4. Set up Supabase

1. In the Supabase SQL editor, run `backend/supabase/schema.sql`.
2. Enable vector search and create the RAG table, function and deduplication column:

```sql
create extension if not exists vector;

alter table lectures add column if not exists content_hash text;
create index if not exists lectures_content_hash_idx on lectures (content_hash);

create table if not exists transcript_embeddings (
  id uuid primary key default gen_random_uuid(),
  lecture_id uuid references lectures(id) on delete cascade not null,
  chunk_text text not null,
  chunk_start numeric not null,
  chunk_end numeric not null,
  embedding vector(384) not null
);

create or replace function match_transcript_chunks(
  query_embedding vector(384),
  match_lecture_id uuid,
  match_count int default 5
)
returns table (chunk_text text, chunk_start numeric, chunk_end numeric, similarity float)
language sql stable as $$
  select chunk_text, chunk_start, chunk_end,
         1 - (embedding <=> query_embedding) as similarity
  from transcript_embeddings
  where lecture_id = match_lecture_id
  order by embedding <=> query_embedding
  limit match_count;
$$;
```

3. Under **Storage**, create a private bucket named `outputs`.

### 5. Configure environment variables

Create `backend/.env` (see [Configuration](#configuration) for the full list):

```env
GROQ_API_KEY=your_groq_api_key

SUPABASE_URL=https://your-project.supabase.co
SUPABASE_ANON_KEY=your_anon_key
SUPABASE_SERVICE_ROLE_KEY=your_service_role_key
SUPABASE_JWT_SECRET=your_jwt_secret

B2_KEY_ID=your_b2_key_id
B2_APPLICATION_KEY=your_b2_application_key
B2_BUCKET_NAME=your_bucket_name
B2_ENDPOINT_URL=https://s3.your-region.backblazeb2.com
```

Create `frontend/.env`:

```env
VITE_SUPABASE_URL=https://your-project.supabase.co
VITE_SUPABASE_ANON_KEY=your_anon_key
```

### 6. Run the application

Start the backend from inside the `backend` folder:

```bash
uvicorn api.main:app --reload --port 8000
```

In a second terminal, start the frontend:

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000**, create an account and process your first lecture.

> **Note:** The backend must be started from the `backend` directory, because modules such as `utils` and `transcription` are imported relative to it. If you deploy the frontend elsewhere, add its URL to `allow_origins` in `backend/api/main.py`.

---

## Configuration

### Environment variables

| Variable | Location | Required | Purpose |
|---|---|---|---|
| `GROQ_API_KEY` | backend | Yes | LLM access for summaries, glossary, quizzes, grading and RAG |
| `SUPABASE_URL` | backend | Yes | Supabase project URL |
| `SUPABASE_ANON_KEY` | backend | Yes | Public Supabase key |
| `SUPABASE_SERVICE_ROLE_KEY` | backend | Yes | Server-side database and storage access |
| `SUPABASE_JWT_SECRET` | backend | Yes | JWT configuration |
| `B2_KEY_ID`, `B2_APPLICATION_KEY` | backend | Yes | Backblaze B2 credentials |
| `B2_BUCKET_NAME`, `B2_ENDPOINT_URL` | backend | Yes | Backblaze B2 bucket and S3 endpoint |
| `RAG_SIMILARITY_THRESHOLD` | backend | No | Minimum similarity for a grounded answer (default `0.25`) |
| `RAG_TOP_K` | backend | No | Number of chunks retrieved (default `5`) |
| `RAG_ALLOW_GENERAL_FALLBACK` | backend | No | Allow general-knowledge answers (default `true`) |
| `RAG_MAX_TOKENS` | backend | No | Token budget for chatbot answers (default `1500`) |
| `VITE_SUPABASE_URL` | frontend | Yes | Supabase project URL for the browser client |
| `VITE_SUPABASE_ANON_KEY` | frontend | Yes | Public Supabase key for the browser client |

### Tunable settings (`backend/utils/config.py`)

| Setting | Default | Effect |
|---|---|---|
| `MODEL_NAME` | `openai/gpt-oss-20b` | Groq model used for all generation |
| `WHISPER_MODEL_SIZE` | `base` | Whisper accuracy versus speed |
| `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE` | `cuda` / `float16` | Falls back to `cpu` / `int8` automatically |
| `CHUNK_MAX_WORDS` | `1000` | Words per generation chunk |
| `MCQS_PER_CHUNK` | `3` | MCQs generated per chunk |
| `MAX_SHORT_ANSWERS` | `3` | Short-answer questions kept per lecture (in `quiz_generator.py`) |

---

## Experiments and Evaluation

The repository includes reproducible experiment scripts that run against already-transcribed lectures without re-uploading or modifying the database.

### Combined versus separate generation calls

`generation_ablation.py` compares one combined call per chunk against five separate calls (technical summary, simple summary, glossary, MCQs, short answers) on the same 1000-word chunk.

| Mode | LLM calls per chunk | Total tokens | LLM time |
|---|---|---|---|
| Separate (run 1) | 5 | 11,337 | 30.9 s |
| Separate (run 2) | 5 | 11,692 | 39.8 s |
| **Combined** | **1** | **3,866** | **3.1 s** |

The combined approach used about **67% fewer tokens** and was roughly **10x faster** for the same outputs, which is critical when working within Groq's free-tier rate limits.

### Chunk-size ablation

`chunk_ablation.py` measures the effect of the generation chunk size on three lectures of 15.6, 20.2 and 29.9 minutes.

| Lecture length | Chunk size | Chunks / LLM calls | LLM time | Failed chunks | MCQs | Glossary terms |
|---|---|---|---|---|---|---|
| 15.6 min | 500 | 5 | 32.2 s | 0 | 15 | 48 |
| 15.6 min | 1000 | 3 | 58.8 s | 0 | 9 | 41 |
| 15.6 min | 1500 | 2 | 51.9 s | 0 | 6 | 32 |
| 20.2 min | 500 | 7 | 85.4 s | 0 | 21 | 66 |
| 20.2 min | 1000 | 4 | 78.5 s | 0 | 12 | 41 |
| 20.2 min | 1500 | 3 | 75.0 s | 1 | 6 | 22 |
| 29.9 min | 500 | 12 | 205.2 s | 0 | 36 | 146 |
| 29.9 min | 1000 | 6 | 161.6 s | 2 | 12 | 53 |
| 29.9 min | 1500 | 4 | 128.8 s | 0 | 12 | 73 |

Smaller chunks give denser coverage (more questions and glossary terms) at the cost of more API calls, while larger chunks reduce calls but increase the risk of truncated or failed responses. A size of 1000 words is used as the default balance between coverage, cost and request count.

### Running the experiments

```bash
cd backend

# Count chunks for each size (free, no LLM calls)
python chunk_ablation.py count LECTURE_ID

# Real chunk-size run (uses Groq tokens)
python chunk_ablation.py run LECTURE_ID --size 1000

# Combined vs separate generation
python generation_ablation.py LECTURE_ID --mode separate --max-chunks 1
python generation_ablation.py LECTURE_ID --mode combined --max-chunks 1

# Per-stage pipeline timings for processed lectures
python view_timings.py
```

Results are appended to `chunk_ablation_results.csv` and `generation_ablation_results.csv`.

---

## Design Decisions

- **Asynchronous processing.** Uploads return immediately and processing happens in a background task, so long lectures never block the HTTP request.
- **Real progress, not a fake bar.** The pipeline writes `progress_pct` and `progress_stage` at each checkpoint, and the frontend polls these values.
- **Segmented transcription.** Audio is split into 10-minute windows to keep memory usage predictable on long lectures, with timestamps re-offset to match the original video.
- **Single structured LLM call.** One JSON response per chunk minimizes tokens, latency and rate-limit pressure.
- **Separate retrieval chunks.** Small overlapping chunks give the chatbot precise matches and tight timestamps without affecting generation quality.
- **Honest answers.** Every chatbot answer is labelled `lecture`, `general_knowledge` or `not_covered`.
- **Resilient external calls.** Exponential backoff for rate limits and timeouts, immediate failure on daily quota exhaustion, and retrying authentication on transient network errors (503) while rejecting bad tokens (401).
- **Cost-aware storage.** Large videos live in Backblaze B2, small generated files live in Supabase Storage, and duplicate uploads share both.
- **Security by default.** JWT verification on every protected route, per-user filtering in every query and row-level security policies on all tables.

---

## Roadmap

- [x] Audio extraction and segmented transcription
- [x] SRT and VTT subtitle generation
- [x] Dual-mode summaries and auto glossary
- [x] Quiz generation, AI grading and weak-area detection
- [x] RAG-based Lecture Companion with timestamp citations
- [x] React frontend with authentication, history and live progress
- [x] Content-hash deduplication across users
- [ ] Persistent job queue (for example Celery or Redis) for horizontal scaling
- [ ] Multilingual transcription and translated summaries
- [ ] Export of summaries and glossaries to PDF
- [ ] Quiz performance analytics across lectures

---

## Contributors

| Name |
|---|
| Anjali Pal |
| Geetank Sahare |
| Sahil Singh |

Developed as a Final Year B.Tech project.

---

## License

This project is developed for educational and research purposes.