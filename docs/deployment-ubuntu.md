# Ubuntu deployment

## Install the environment

```bash
git clone <repository-url> /opt/ai_center_optimize
cd /opt/ai_center_optimize
cp .env.example .env
bash scripts/install-ubuntu.sh
bash scripts/healthcheck.sh
```

## Notes

- Do not store secrets directly in Git.
- Create a dedicated system user for the service in production.
- Enable only the services you need to save RAM.
- Keep GGUF models outside Git, in the `models/` directory.
