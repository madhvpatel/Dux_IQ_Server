# Docker Deployment

This project can run as two containers:

- `api`: FastAPI backend on port `8000`
- `frontend`: Expo web export served by nginx on port `8081`

## Environment

Create a local `.env` file before running Compose. You can start from `.env.example`:

```bash
cp .env.example .env
```

Then edit `.env`:

```bash
DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5432/duxiq_local
GROQ_API_KEY=your_groq_key
GROQ_MODEL=qwen/qwen3-32b
EXPO_PUBLIC_BACKEND_URL=
FRONTEND_PORT=8082
```

For cloud deployment, set `DATABASE_URL` to the managed Postgres connection string in the provider secret store. For local Docker with Postgres running on your host machine, use:

```bash
DATABASE_URL=postgresql://postgres:postgres@host.docker.internal:5432/duxiq_local
```

## Build And Run

```bash
docker compose up --build
```

Open:

- API health: `http://localhost:8000/health`
- API docs: `http://localhost:8000/docs`
- Frontend web app: `http://localhost:8082`

For access from another machine on the network, open the frontend host and port:

```text
http://<docker-host-ip>:8082
```

The web app uses same-origin API calls by default, and the frontend nginx container proxies `/api/*` to the backend container. Do not set `EXPO_PUBLIC_BACKEND_URL` for this Docker deployment unless you intentionally want browsers to call a separate public API origin.

## Backend Only

```bash
docker build -t duxiq-api .
docker run --rm -p 8000:8000 \
  -e DATABASE_URL="$DATABASE_URL" \
  -e GROQ_API_KEY="$GROQ_API_KEY" \
  -e GROQ_MODEL="${GROQ_MODEL:-qwen/qwen3-32b}" \
  duxiq-api
```

## Notes

- The backend image includes the checked-in `kb_index/` directory. If the KB changes, rebuild it locally with `python kb_build.py --force`, then rebuild the Docker image.
- The first backend startup loads the sentence-transformer model, so startup can take several seconds.
- Set `HF_TOKEN` if Hugging Face rate limiting becomes an issue during image build or first startup.
- Do not put real database URLs or API keys in `docker-compose.yml`; use `.env` locally and cloud secrets in hosted environments.
