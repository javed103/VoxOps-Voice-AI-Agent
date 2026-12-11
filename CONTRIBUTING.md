# Contributing to VoxOps

1. Copy `.env.example` to `.env` (leave `GROQ_API_KEY` blank for offline Mock mode).
2. Run backend tests & voice evals:
   ```bash
   cd backend
   pytest -v
   cd ..
   python evals/run_voice_evals.py --ci
   ```
3. Build frontend:
   ```bash
   cd frontend
   npm install
   npm run build
   ```
