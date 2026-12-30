"""Shared set-up: stand-in models and the embedded vector store, so tests need no downloads and no Docker."""
import os

os.environ["SG_FAKE_MODELS"] = "1"
os.environ.setdefault("SG_QDRANT_URL", "")
