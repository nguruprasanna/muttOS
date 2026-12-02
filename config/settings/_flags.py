"""Set by ``config.settings.demo`` BEFORE it imports ``prod``, so the production
checks know they are building the shared demo server. Never set it anywhere else."""

DEMO = False
