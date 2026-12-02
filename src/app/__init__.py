"""Application composition root and worker threads."""

# Preload Pydantic domain models before PySide6/shiboken6 installs its __import__ hook.
import src.domain.models as _preload_domain_models

del _preload_domain_models
