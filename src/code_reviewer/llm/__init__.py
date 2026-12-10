"""Слой взаимодействия с языковыми моделями."""

from __future__ import annotations

from .client import FallbackCallback, FallbackLLMClient, OpenAICompatClient, client_from_config
from .keys import (
    KeyPool,
    StoredKeyEntry,
    add_api_key,
    clear_api_keys,
    list_key_entries,
    load_api_keys,
    mask_key,
    read_api_keys,
    remove_api_key,
    resolve_api_key_file,
)
from .local_models import (
    LocalModel,
    LocalModelsStore,
    add_local_model,
    clear_local_models,
    global_local_models_path,
    list_ollama_installed_models,
    load_local_models,
    project_local_models_path,
    remove_local_model,
    resolve_active_local_model,
    resolve_local_models_path,
    select_local_model,
)
from .protocol import LLMClient

__all__ = [
    "FallbackCallback",
    "FallbackLLMClient",
    "KeyPool",
    "LLMClient",
    "LocalModel",
    "LocalModelsStore",
    "OpenAICompatClient",
    "StoredKeyEntry",
    "add_api_key",
    "add_local_model",
    "clear_api_keys",
    "clear_local_models",
    "client_from_config",
    "global_local_models_path",
    "list_key_entries",
    "list_ollama_installed_models",
    "load_api_keys",
    "load_local_models",
    "mask_key",
    "project_local_models_path",
    "read_api_keys",
    "remove_api_key",
    "remove_local_model",
    "resolve_active_local_model",
    "resolve_api_key_file",
    "resolve_local_models_path",
    "select_local_model",
]
