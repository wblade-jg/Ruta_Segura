"""Configuración central de la capa de agentes de Ruta Segura.

Reúne el aviso académico, las rutas de las colecciones Chroma, los nombres de
los modelos de Gemini y la carga segura de ``GOOGLE_API_KEY`` desde ``.env``.
Los clientes de LangChain se importan de forma perezosa para que el resto del
proyecto pueda importarse sin red ni clave.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ruta_segura.core import ACADEMIC_NOTICE, BASE_DIR

# ---------------------------------------------------------------------------
# Rutas del proyecto
# ---------------------------------------------------------------------------
KNOWLEDGE_BASE_DIR = BASE_DIR / "base_conocimiento"
SAFE_POINT_SHEETS_PATH = BASE_DIR / "datos_mapa" / "fichas_puntos_seguros.txt"
IMAGES_DIR = BASE_DIR / "imagenes"
EVACUEE_REGISTRY_PATH = BASE_DIR / "registro_evacuados.txt"
ENV_FILE = BASE_DIR / ".env"
ENV_EXAMPLE = BASE_DIR / ".env.example"

CHROMA_DIR = BASE_DIR / "chroma_db"
CHROMA_REGULATIONS_DIR = CHROMA_DIR / "normativa"
CHROMA_PLACES_DIR = CHROMA_DIR / "lugares"
REGULATIONS_COLLECTION = "normativa"
PLACES_COLLECTION = "lugares"
EVAL_DIR = BASE_DIR / "salidas" / "eval"

# ---------------------------------------------------------------------------
# Observabilidad (Phoenix, opcional)
# ---------------------------------------------------------------------------
PHOENIX_PROJECT_DEFAULT = "ruta-segura"
PHOENIX_ENDPOINT_DEFAULT = "http://localhost:6006"

# ---------------------------------------------------------------------------
# Modelos y parámetros de recuperación
# ---------------------------------------------------------------------------
LLM_MODEL = "gemini-3.1-flash-lite"
EMBEDDINGS_MODEL = "gemini-embedding-2-preview"
LLM_TEMPERATURE = 0.0
TOP_K_REGULATIONS = 4
TOP_K_PLACES = 5


class ConfigurationError(RuntimeError):
    """Error de configuración con un mensaje apto para mostrar al usuario."""


def load_env() -> None:
    """Carga ``.env`` en ``os.environ`` sin sobrescribir variables existentes."""
    try:
        from dotenv import load_dotenv
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfigurationError(
            "Falta la dependencia python-dotenv. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    load_dotenv(ENV_FILE, override=False)


def get_api_key(*, required: bool = True) -> str | None:
    """Devuelve ``GOOGLE_API_KEY`` o explica cómo configurarla.

    Nunca imprime ni registra el valor de la clave.
    """
    load_env()
    value = os.getenv("GOOGLE_API_KEY", "").strip()
    if value:
        return value
    if not required:
        return None
    raise ConfigurationError(
        "Falta la variable GOOGLE_API_KEY.\n"
        "  1) Copia el archivo de ejemplo:  cp .env.example .env\n"
        "  2) Edita .env y asigna tu clave de Google AI Studio.\n"
        "     Puedes obtenerla en: https://aistudio.google.com/app/apikey\n"
        "  3) Vuelve a ejecutar:  streamlit run app.py\n"
        "No subas .env al repositorio: ya está en .gitignore."
    )


def create_embeddings(**kwargs: Any) -> Any:
    """Crea el modelo de embeddings de Gemini que usan las colecciones Chroma."""
    try:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfigurationError(
            "Falta langchain-google-genai. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    return GoogleGenerativeAIEmbeddings(
        model=EMBEDDINGS_MODEL,
        api_key=get_api_key(),
        **kwargs,
    )


def create_llm(**kwargs: Any) -> Any:
    """Crea el LLM de Gemini del orquestador (temperatura 0 por reproducibilidad)."""
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfigurationError(
            "Falta langchain-google-genai. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    params: dict[str, Any] = {
        "model": LLM_MODEL,
        "temperature": LLM_TEMPERATURE,
        "api_key": get_api_key(),
    }
    params.update(kwargs)
    return ChatGoogleGenerativeAI(**params)


def create_chroma_client(directory: Path | str = CHROMA_DIR) -> Any:
    """Abre (o crea) una base persistente de Chroma en el directorio indicado."""
    try:
        from chromadb import PersistentClient
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfigurationError(
            "Falta chromadb. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    target_path = Path(directory)
    target_path.mkdir(parents=True, exist_ok=True)
    return PersistentClient(path=str(target_path))


def is_phoenix_enabled() -> bool:
    """True si ``PHOENIX_ENABLED`` activa la telemetría opcional."""
    load_env()
    value = os.getenv("PHOENIX_ENABLED", "").strip().lower()
    return value in {"1", "true", "yes", "si", "sí", "on"}


def get_phoenix_project() -> str:
    """Nombre del proyecto en Phoenix (por defecto ``ruta-segura``)."""
    load_env()
    return os.getenv("PHOENIX_PROJECT", "").strip() or PHOENIX_PROJECT_DEFAULT


def get_phoenix_endpoint() -> str:
    """URL base del colector Phoenix (por defecto ``http://localhost:6006``)."""
    load_env()
    return (
        os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "").strip()
        or PHOENIX_ENDPOINT_DEFAULT
    )


def get_phoenix_api_key() -> str | None:
    """Devuelve ``PHOENIX_API_KEY`` si está configurada; nunca la imprime."""
    load_env()
    value = os.getenv("PHOENIX_API_KEY", "").strip()
    return value or None


__all__ = [
    "ACADEMIC_NOTICE",
    "CHROMA_DIR",
    "CHROMA_PLACES_DIR",
    "CHROMA_REGULATIONS_DIR",
    "ConfigurationError",
    "EMBEDDINGS_MODEL",
    "ENV_EXAMPLE",
    "ENV_FILE",
    "EVACUEE_REGISTRY_PATH",
    "EVAL_DIR",
    "IMAGES_DIR",
    "KNOWLEDGE_BASE_DIR",
    "LLM_MODEL",
    "LLM_TEMPERATURE",
    "PHOENIX_ENDPOINT_DEFAULT",
    "PHOENIX_PROJECT_DEFAULT",
    "PLACES_COLLECTION",
    "REGULATIONS_COLLECTION",
    "SAFE_POINT_SHEETS_PATH",
    "TOP_K_PLACES",
    "TOP_K_REGULATIONS",
    "create_chroma_client",
    "create_embeddings",
    "create_llm",
    "get_api_key",
    "get_phoenix_api_key",
    "get_phoenix_endpoint",
    "get_phoenix_project",
    "is_phoenix_enabled",
    "load_env",
]
