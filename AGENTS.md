# Agent notes

Read `ML_CONTRACT.md` for the v2 wire format, `docs/integration.md` for service boundaries and current v1 gaps, and `docs/superpowers/specs/2026-12-03-resume-ai-design.md` for agreed behavior. Keep the eight `profile` fields compatible with the vacancy matching service. Advice must use the desired position found in the resume.

Use Python 3.12. Run `python -m pip install -r requirements-dev.txt` and `python -m pytest -q`. The service accepts DOCX only. Never commit real resumes, generated analyses, API keys, or `.env` files. Keep TLS verification enabled. The backend currently uses PDF/v1; do not claim end-to-end integration until its v2 migration is tested.
