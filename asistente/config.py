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

from ruta_segura.core import AVISO_ACADEMICO, BASE_DIR

# El aviso académico vive en ``ruta_segura.core`` para que la interfaz, los
# mapas y el orquestador usen exactamente el mismo texto.

# ---------------------------------------------------------------------------
# Rutas del proyecto
# ---------------------------------------------------------------------------
BASE_CONOCIMIENTO = BASE_DIR / "base_conocimiento"
FICHAS_PUNTOS_SEGUROS = BASE_DIR / "datos_mapa" / "fichas_puntos_seguros.txt"
IMAGENES = BASE_DIR / "imagenes"
REGISTRO_EVACUADOS = BASE_DIR / "registro_evacuados.txt"
ENV_FILE = BASE_DIR / ".env"
ENV_EXAMPLE = BASE_DIR / ".env.example"

CHROMA_DIR = BASE_DIR / "chroma_db"
CHROMA_NORMATIVA_DIR = CHROMA_DIR / "normativa"
CHROMA_LUGARES_DIR = CHROMA_DIR / "lugares"
COLECCION_NORMATIVA = "normativa"
COLECCION_LUGARES = "lugares"
EVAL_DIR = BASE_DIR / "salidas" / "eval"

# ---------------------------------------------------------------------------
# Observabilidad (Phoenix, opcional)
# ---------------------------------------------------------------------------
PHOENIX_PROJECT_DEFAULT = "ruta-segura"
PHOENIX_ENDPOINT_DEFAULT = "http://localhost:6006"

# ---------------------------------------------------------------------------
# Modelos y parámetros de recuperación
# ---------------------------------------------------------------------------
MODELO_LLM = "gemini-3.1-flash-lite"
MODELO_EMBEDDINGS = "gemini-embedding-2-preview"
TEMPERATURA_LLM = 0.0
TOP_K_NORMATIVA = 4
TOP_K_LUGARES = 5


class ConfiguracionError(RuntimeError):
    """Error de configuración con un mensaje apto para mostrar al usuario."""


def cargar_entorno() -> None:
    """Carga ``.env`` en ``os.environ`` sin sobrescribir variables existentes."""
    try:
        from dotenv import load_dotenv
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfiguracionError(
            "Falta la dependencia python-dotenv. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    load_dotenv(ENV_FILE, override=False)


def obtener_api_key(*, obligatoria: bool = True) -> str | None:
    """Devuelve ``GOOGLE_API_KEY`` o explica cómo configurarla.

    Nunca imprime ni registra el valor de la clave.
    """
    cargar_entorno()
    valor = os.getenv("GOOGLE_API_KEY", "").strip()
    if valor:
        return valor
    if not obligatoria:
        return None
    raise ConfiguracionError(
        "Falta la variable GOOGLE_API_KEY.\n"
        "  1) Copia el archivo de ejemplo:  cp .env.example .env\n"
        "  2) Edita .env y asigna tu clave de Google AI Studio.\n"
        "     Puedes obtenerla en: https://aistudio.google.com/app/apikey\n"
        "  3) Vuelve a ejecutar:  streamlit run app.py\n"
        "No subas .env al repositorio: ya está en .gitignore."
    )


def crear_embeddings(**kwargs: Any) -> Any:
    """Crea el modelo de embeddings de Gemini que usan las colecciones Chroma."""
    try:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfiguracionError(
            "Falta langchain-google-genai. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    return GoogleGenerativeAIEmbeddings(
        model=MODELO_EMBEDDINGS,
        api_key=obtener_api_key(),
        **kwargs,
    )


def crear_llm(**kwargs: Any) -> Any:
    """Crea el LLM de Gemini del orquestador (temperatura 0 por reproducibilidad)."""
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfiguracionError(
            "Falta langchain-google-genai. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    parametros: dict[str, Any] = {
        "model": MODELO_LLM,
        "temperature": TEMPERATURA_LLM,
        "api_key": obtener_api_key(),
    }
    parametros.update(kwargs)
    return ChatGoogleGenerativeAI(**parametros)


def crear_cliente_chroma(directorio: Path | str = CHROMA_DIR) -> Any:
    """Abre (o crea) una base persistente de Chroma en el directorio indicado."""
    try:
        from chromadb import PersistentClient
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise ConfiguracionError(
            "Falta chromadb. "
            "Instala el proyecto con: pip install -r requirements.txt"
        ) from exc
    ruta = Path(directorio)
    ruta.mkdir(parents=True, exist_ok=True)
    return PersistentClient(path=str(ruta))


def phoenix_habilitado() -> bool:
    """True si ``PHOENIX_ENABLED`` activa la telemetría opcional."""
    cargar_entorno()
    valor = os.getenv("PHOENIX_ENABLED", "").strip().lower()
    return valor in {"1", "true", "yes", "si", "sí", "on"}


def phoenix_project() -> str:
    """Nombre del proyecto en Phoenix (por defecto ``ruta-segura``)."""
    cargar_entorno()
    return os.getenv("PHOENIX_PROJECT", "").strip() or PHOENIX_PROJECT_DEFAULT


def phoenix_endpoint() -> str:
    """URL base del colector Phoenix (por defecto ``http://localhost:6006``)."""
    cargar_entorno()
    return (
        os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "").strip()
        or PHOENIX_ENDPOINT_DEFAULT
    )


def phoenix_api_key() -> str | None:
    """Devuelve ``PHOENIX_API_KEY`` si está configurada; nunca la imprime."""
    cargar_entorno()
    valor = os.getenv("PHOENIX_API_KEY", "").strip()
    return valor or None


__all__ = [
    "AVISO_ACADEMICO",
    "BASE_CONOCIMIENTO",
    "CHROMA_DIR",
    "CHROMA_LUGARES_DIR",
    "CHROMA_NORMATIVA_DIR",
    "COLECCION_LUGARES",
    "COLECCION_NORMATIVA",
    "ConfiguracionError",
    "ENV_EXAMPLE",
    "ENV_FILE",
    "EVAL_DIR",
    "FICHAS_PUNTOS_SEGUROS",
    "IMAGENES",
    "MODELO_EMBEDDINGS",
    "MODELO_LLM",
    "PHOENIX_ENDPOINT_DEFAULT",
    "PHOENIX_PROJECT_DEFAULT",
    "REGISTRO_EVACUADOS",
    "TEMPERATURA_LLM",
    "TOP_K_LUGARES",
    "TOP_K_NORMATIVA",
    "cargar_entorno",
    "crear_cliente_chroma",
    "crear_embeddings",
    "crear_llm",
    "obtener_api_key",
    "phoenix_api_key",
    "phoenix_endpoint",
    "phoenix_habilitado",
    "phoenix_project",
]
