# OrbisERP AI Layer — Backend Foundation

Dedicated backend foundation for the **OrbisERP AI Layer** (Orbis Car Manufacturing Pvt. Ltd.).

This service acts as an asynchronous AI processing layer that communicates with **Groq LLM** on the backend and bridges with **ERPNext v16** via secured REST APIs without disturbing or modifying core ERPNext workflows.

---

## 1. Architecture Overview

```text
[ERPNext Desk + ORB Assistant (http://localhost:8080)]
               │
               ▼ (Browser Fetch / CORS)
[Orbis AI Backend (FastAPI :8000)]
       │                      │
       ▼ (Server-Side HTTPS)  ▼ (Server-Side REST / Token Auth)
  [Groq Cloud API]       [ERPNext Backend (:8080)]
```

### Why a Standalone FastAPI Microservice?
1. **Asynchronous Concurrency**: AI workloads (LLM generation, token streaming, tool executions) are I/O bound. FastAPI (async ASGI) handles streaming without blocking ERPNext's synchronous Gunicorn WSGI workers.
2. **Zero Core Risk**: If the AI service restarts, scales, or hits external API limits, ERPNext core manufacturing, stock, and finance operations remain completely unaffected.
3. **Dependency Isolation**: AI dependencies (`pydantic`, `groq`, `httpx`) are isolated in their own virtual environment, preserving Frappe's Python 3.14 environment integrity.

---

## 2. Directory Structure

```text
ai-backend/
├── .env.example          # Environment variable template (placeholders only)
├── .gitignore            # Git exclusion rules for virtualenvs and secrets
├── requirements.txt      # Initial foundation dependencies
├── README.md             # This setup and architecture documentation
└── app/
    ├── __init__.py
    ├── main.py           # FastAPI entry point & CORS configuration
    ├── core/
    │   ├── __init__.py
    │   └── config.py     # Pydantic Settings & environment validation
    └── api/
        ├── __init__.py
        └── routes/
            ├── __init__.py
            └── health.py # Health & status monitoring endpoint
```

---

## 3. Run ORB with the ERPNext Docker stack

The repository's `frappe_docker/pwd.yml` builds the compatible ORB Frappe app and the AI service as part of the single `frappe_docker` Compose project. It keeps ERPNext on port `8080`, runs the AI API on port `8000`, and stores voice enrollment data in a named Docker volume.

Keep `ai-backend/.env` in place and populate its Groq and ERPNext API credentials. Do not copy `.env.example` over an existing `.env`.

From the repository root:

```powershell
docker compose -p frappe_docker -f frappe_docker/pwd.yml up -d --build
docker exec frappe_docker-backend-1 bench --site frontend install-app orb_ai
docker exec frappe_docker-backend-1 bench build --app orb_ai
docker compose -p frappe_docker -f frappe_docker/pwd.yml restart backend frontend websocket ai-backend
```

Open `http://localhost:8080` and sign into the existing ERPNext site. The ORB button appears at the lower-right of the Desk. The microphone control starts browser speech recognition only after you press it.

Check the API without sending a prompt to the language model at `http://localhost:8000/api/health`.

---

## 4. Endpoints Available in Foundation

* **`GET /`**: Service verification index.
* **`GET /api/health`**: Health status and configured integration checks.
* **`POST /api/voice/text-query`**: Authenticated ERP chat and command endpoint used by the Desk assistant.

---

## 5. Security & Isolation Controls

* **Zero Secret Exposure**: No API keys, passwords, or salts exist in repository files or client-facing responses.
* **Database Isolation**: The AI layer does **not** connect directly to MariaDB. It uses authenticated server-to-server REST interfaces.
* **Frappe Session Validation**: The API verifies the signed ERPNext `sid` cookie; it does not trust a user ID supplied by the browser.
* **Role Checks**: ERP tools apply the authenticated user's ERPNext roles and permissions before running an action.

