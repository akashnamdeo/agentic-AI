# Resume Screening Agent

An LLM agent that screens resumes against a job description, keeps a candidate tracker, remembers the conversation, and drafts emails to candidates. It is built as a production-style service: a LangGraph plan-and-execute agent behind a FastAPI backend, a Streamlit UI, Postgres for state, S3 for files, and deployment to Kubernetes (kind locally, Amazon EKS in AWS).

## What it does

- **Bulk upload:** a recruiter uploads a job description and many resumes (PDF, TXT or MD) in one go. Files are stored in S3 under a per-session prefix.
- **Screening:** the agent reads each resume, extracts structured facts with the LLM, and scores the candidate **in Python** against the JD's scoring rule. Each candidate is shortlisted or rejected and the resume file is moved to the matching folder.
- **Candidate tracker:** every screened candidate is a row in Postgres (score, decision, matched skills, email).
- **Chat memory:** follow-up questions work ("draft an interview invite for each shortlisted candidate") because conversation state is persisted with the LangGraph Postgres checkpointer.
- **Email drafts:** drafts are saved to S3 and are never sent.

## How the agent works

```mermaid
flowchart LR
    A[input_guard] -->|ok| B[planner]
    A -->|blocked| G[guard_fallback]
    B --> C[action_guard]
    C -->|ok| D[executor]
    C -->|blocked| G
    D -->|more steps| D
    D --> E[score_check]
    E -->|corrections| D
    E --> F[responder]
```

| Node | Role |
| --- | --- |
| `input_guard` | LLM classifier that blocks jailbreaks, off-topic and discriminatory requests (for example age-based filtering), and checks the JD for prompt injection |
| `planner` | Writes a step-by-step plan from the workspace snapshot, the tracker and the conversation history |
| `action_guard` | Python rules on the plan (step limit, the JD can never be modified) |
| `executor` | Runs one plan step at a time with tools (`list_files`, `read_file`, `add_candidate`, `update_candidate`, `move_file`, `write_draft`) |
| `score_check` | Recomputes every new candidate's score deterministically in Python and adds correction steps when the LLM got it wrong |
| `responder` | Writes the final answer from the step results only |

### Reliability and safety choices

- **Deterministic scoring.** The LLM only extracts facts (skills, years of experience) through structured output; a dynamic Pydantic model restricts skills to the JD's own list. The score itself is plain Python and covered by unit tests.
- **Prompt-injection defence in depth.** Resumes are checked by a document guard before the LLM sees them. A flagged resume is recorded in S3, and the tools refuse to add or move it even if the planner asks them to.
- **Guards fail closed.** If a guard cannot run, the request is blocked with a generic message and the details go to the logs.
- **Tenant isolation.** The session id comes from the run config, never from the LLM, and every S3 key and tracker row is scoped to it.
- **Loop limits.** Each executor step has its own recursion limit, and the whole graph has an overall limit.
- **Safe file moves.** S3 has no rename, so a move is copy, verify, then delete; a move into the same folder is a no-op.

## Tech stack

| Area | Tools |
| --- | --- |
| Agent | LangGraph (plan-and-execute), LangChain tools, OpenAI `gpt-4o-mini`, Pydantic structured output |
| Backend | Python 3.13, FastAPI, Uvicorn, pydantic-settings, boto3, pypdf |
| State | PostgreSQL 16 (candidate tracker), LangGraph `PostgresSaver` (chat memory), psycopg 3 with a connection pool |
| Storage | Amazon S3 |
| UI | Streamlit |
| Packaging | uv, multi-stage Docker images, Docker Compose |
| Kubernetes | kind (local), Amazon EKS via eksctl, Helm, HPA, metrics-server |
| AWS | ECR, IAM Roles for Service Accounts (IRSA), AWS Load Balancer Controller (ALB), EBS CSI driver (gp3), Secrets Manager |
| Secrets | External Secrets Operator syncing AWS Secrets Manager into Kubernetes Secrets |
| Testing | pytest, plus scripts that exercise each module against real services |

## Repository layout

```
backend/
  src/resume_agent/
    agent.py        LangGraph graph, nodes and routers
    api.py          FastAPI app (sessions, uploads, chat, history, health and readiness)
    config.py       settings from environment variables
    db.py           Postgres pool and schema
    guards.py       task, document and plan guards
    prompts.py      planner, executor and responder prompts
    screening.py    JD parsing, fact extraction and Python scoring
    tools.py        tools exposed to the executor
    tracker.py      candidate tracker (Postgres)
    workspace.py    S3 workspace (upload, read, move, drafts, flags)
  scripts/          manual checks for each module and an end-to-end agent run
  tests/            unit tests for scoring
  Dockerfile
frontend/
  app.py            Streamlit UI
  Dockerfile
k8s/                manifests for kind (local)
k8s/eks/            EKS cluster config and EKS-specific manifests
sample_data/        sample job description and resumes, including one with a prompt injection
docker-compose.yml
```

## Configuration

The backend reads these environment variables (a local `backend/.env` works too):

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | yes | | OpenAI API key |
| `S3_BUCKET` | yes | | Bucket for resumes, drafts and flags |
| `OPENAI_MODEL` | no | `gpt-4o-mini` | Chat model |
| `AWS_REGION` | no | `ap-south-1` | AWS region |
| `DATABASE_URL` | no | `postgresql://postgres:postgres@localhost:5432/resume_agent` | Postgres connection |
| `MAX_UPLOAD_MB` | no | `5` | Per-file upload limit |

The frontend only needs `API_URL` (default `http://localhost:8000`) and holds no secrets.

## Running it

### 1. Locally with uv

```bash
docker run -d --name resume-pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=resume_agent -p 5432:5432 postgres:16

cd backend
uv sync
uv run pytest
uv run uvicorn resume_agent.api:app --reload --port 8000

cd ../frontend
uv sync
uv run streamlit run app.py
```

AWS credentials for S3 come from your normal AWS CLI profile. Open http://localhost:8501, upload `sample_data/`, and ask the agent to "Screen all resumes against the job description".

### 2. Docker Compose

```bash
docker compose up --build
```

Starts Postgres, the backend and the frontend with health-checked startup order. Local AWS credentials are mounted read-only.

### 3. Kubernetes on kind

`k8s/kind-config.yaml` creates a cluster with one control-plane node and two workers (pinned to Kubernetes 1.34). Images are loaded with `kind load docker-image`, ingress-nginx serves `http://localhost`, and secrets come from AWS Secrets Manager through External Secrets Operator (`k8s/setup-secrets.ps1`).

### 4. Amazon EKS

`k8s/eks/cluster.yaml` defines the cluster, the managed node group, the OIDC provider, the IRSA service accounts and the add-ons. The deployment order is:

1. Push both images to ECR.
2. `eksctl create cluster -f k8s/eks/cluster.yaml`
3. Apply the gp3 StorageClass.
4. Install the AWS Load Balancer Controller and External Secrets Operator with Helm, reusing the eksctl service accounts.
5. Apply the ConfigMap, SecretStore and ExternalSecret.
6. Apply Postgres, the backend, the frontend and the HPA.
7. Apply the Ingress; the controller creates an internet-facing ALB.

On EKS no static AWS keys exist in the cluster: the backend reaches S3 and ESO reaches Secrets Manager through their own least-privilege IAM roles. Delete the Ingress before deleting the cluster so the ALB is removed too.

## Kubernetes design notes

- Backend: a Deployment with 2 to 5 replicas (HPA on CPU), pod anti-affinity across nodes, a zero-downtime rolling update (`maxUnavailable: 0`), and separate probes: readiness checks Postgres and S3, while liveness checks only the process so a database outage does not restart every pod.
- Postgres: a StatefulSet with a headless Service and a per-pod PVC (EBS gp3 on EKS).
- Frontend: a single replica, because Streamlit keeps session state in memory; scaling it needs sticky sessions.
- Containers run as a non-root user with privilege escalation disabled.

## Known limitations and next steps

- The per-session chat lock lives in one process, so with several backend replicas two messages from the same session can run at once. A Postgres advisory lock would fix this.
- CPU-based autoscaling is a weak signal for an I/O-bound LLM service; scaling on in-flight requests or latency (Prometheus Adapter or KEDA) would be better.
- Planned: a Helm chart for the app with per-environment values, CI/CD with GitHub Actions and OIDC, Terraform for the infrastructure, Prometheus and Grafana for metrics, LLM tracing for token cost, and a cheaper fast path for simple questions.
