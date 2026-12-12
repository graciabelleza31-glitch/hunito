"""Funciones auxiliares: CSS, cliente de Groq, respuestas, transcripción y audio."""
import asyncio
import base64
import io
import re
from datetime import datetime
from pathlib import Path

import streamlit as st
from gtts import gTTS
from openai import APIConnectionError, APIError, OpenAI, RateLimitError

BASE_DIR = Path(__file__).parent
MODELO_CHAT = "openai/gpt-oss-120b"
MODELO_VOZ = "whisper-large-v3-turbo"
GROQ_URL = "https://api.groq.com/openai/v1"
AUDIO_MAX_CARACTERES = 1200  # respuestas muy largas se leen solo en parte

# Voz de Hunito (voces neuronales peruanas de Microsoft Edge: es-PE-CamilaNeural / es-PE-AlexNeural)
# (voz, velocidad, tono). Con alumnos habla un poquito más lento y cálido.
VOCES = {
    "docente": ("es-PE-CamilaNeural", "+0%", "+0Hz"),
    "estudiante": ("es-PE-CamilaNeural", "-6%", "+3Hz"),
}


class HunitoError(Exception):
    """Error con un mensaje amigable listo para mostrar al usuario."""


# ---------------------------------------------------------------- Estilos / imágenes
def cargar_css(nombre_archivo: str = "styles.css") -> None:
    """Lee el CSS externo y lo inyecta en la página."""
    ruta = BASE_DIR / nombre_archivo
    try:
        with open(ruta, encoding="utf-8") as f:
            st.markdown(f"<style>{f.read()}</style>", unsafe_allow_html=True)
    except FileNotFoundError:
        st.warning("No se encontró styles.css; la app se verá con el diseño básico.")


def ruta_avatar(nombre: str = "hunito_avatar.png", respaldo: str = "🌀") -> str:
    """Devuelve la ruta del avatar o un emoji si el archivo no existe."""
    ruta = BASE_DIR / nombre
    return str(ruta) if ruta.exists() else respaldo


@st.cache_data
def imagen_a_base64(nombre: str = "hunito_banner.png") -> str:
    """Devuelve la imagen como data-URI para incrustarla en HTML ('' si no existe)."""
    ruta = BASE_DIR / nombre
    if not ruta.exists():
        return ""
    datos = base64.b64encode(ruta.read_bytes()).decode()
    return f"data:image/png;base64,{datos}"


# ---------------------------------------------------------------- Cliente
@st.cache_resource
def obtener_cliente() -> OpenAI:
    """Crea (una sola vez) el cliente de Groq usando la API Key de secrets."""
    try:
        api_key = st.secrets["GROQ_API_KEY"]
    except Exception:
        raise HunitoError(
            "Falta configurar la API Key en el archivo .streamlit/secrets.toml"
        )
    return OpenAI(api_key=api_key, base_url=GROQ_URL)


# ---------------------------------------------------------------- Hora y texto
def _ahora() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Lima"))
    except Exception:
        return datetime.now()


def saludo_por_hora() -> str:
    hora = _ahora().hour
    if hora < 12:
        return "¡Buenos días"
    if hora < 19:
        return "¡Buenas tardes"
    return "¡Buenas noches"


def hora_actual() -> str:
    """Hora en formato '9:30 A. M.'"""
    ahora = _ahora()
    h = ahora.hour % 12 or 12
    return f"{h}:{ahora.minute:02d} {'A. M.' if ahora.hour < 12 else 'P. M.'}"


def formatear_respuesta(texto: str) -> str:
    """Arregla etiquetas <br> que a veces escribe el modelo."""
    lineas = []
    for linea in texto.splitlines():
        if linea.lstrip().startswith("|"):  # dentro de tablas no hay saltos de línea
            linea = re.sub(r"\s*<br\s*/?>\s*", " · ", linea, flags=re.I)
        lineas.append(linea)
    texto = "\n".join(lineas)
    return re.sub(r"<br\s*/?>", "  \n", texto, flags=re.I)


def limpiar_para_voz(texto: str) -> str:
    """Quita markdown, tablas y emojis para que la voz suene natural."""
    texto = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", texto)           # [txt](url) -> txt
    texto = re.sub(r"^\s*\|?[\s:\-|]+\|?\s*$", "", texto, flags=re.M)  # ---, |---|---|
    texto = texto.replace("|", ". ")
    texto = re.sub(r"[`*_#>~]+", "", texto)
    texto = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u20E3]", "", texto)

    # Cada línea/viñeta termina en pausa (punto), para que no suene todo seguido
    frases = []
    for linea in texto.splitlines():
        linea = re.sub(r"^\s*[-•·]+\s*", "", linea).strip()
        if not linea:
            continue
        if linea[-1] not in ".!?:;…":
            linea += "."
        frases.append(linea)
    texto = re.sub(r"\s{2,}", " ", " ".join(frases)).strip()

    if len(texto) > AUDIO_MAX_CARACTERES:
        corte = texto[:AUDIO_MAX_CARACTERES]
        fin = max(corte.rfind(". "), corte.rfind("? "), corte.rfind("! "))
        texto = (corte[: fin + 1] if fin > 200 else corte) + " Puedes leer el resto en pantalla."
    return texto


# ---------------------------------------------------------------- IA
def generar_respuesta(client: OpenAI, mensajes: list[dict]) -> str:
    """Pide la respuesta al modelo. Lanza HunitoError con mensaje amigable."""
    try:
        respuesta = client.chat.completions.create(
            model=MODELO_CHAT, messages=mensajes, temperature=0.7
        )
    except RateLimitError:
        raise HunitoError("Hunito está recibiendo muchas preguntas. Espera un momento e inténtalo de nuevo. 🌀")
    except APIConnectionError:
        raise HunitoError("No pude conectarme a internet. Revisa tu conexión e inténtalo otra vez.")
    except APIError:
        raise HunitoError("Hunito tuvo un problema para pensar esta vez. Inténtalo de nuevo en unos segundos.")
    except Exception:
        raise HunitoError("Ocurrió algo inesperado. Inténtalo de nuevo.")

    texto = respuesta.choices[0].message.content
    if not texto or not texto.strip():
        raise HunitoError("Hunito no encontró qué responder. ¿Puedes reformular tu pregunta?")
    return formatear_respuesta(texto.strip())


def transcribir_audio(client: OpenAI, datos_audio: bytes) -> str:
    """Transcribe audio con Whisper (Groq). Lanza HunitoError si falla."""
    try:
        resultado = client.audio.transcriptions.create(
            model=MODELO_VOZ, file=("grabacion.wav", datos_audio)
        )
    except APIConnectionError:
        raise HunitoError("No pude conectarme para transcribir tu voz. Revisa tu conexión.")
    except Exception:
        raise HunitoError("No pude entender el audio. Intenta grabarlo de nuevo, un poco más cerca del micrófono.")

    texto = (resultado.text or "").strip()
    if not texto:
        raise HunitoError("No escuché nada en la grabación. ¡Inténtalo otra vez!")
    return texto


async def _sintetizar_edge(texto: str, voz: str, velocidad: str, tono: str) -> bytes:
    import edge_tts

    comunicar = edge_tts.Communicate(texto, voz, rate=velocidad, pitch=tono)
    datos = bytearray()
    async for trozo in comunicar.stream():
        if trozo["type"] == "audio":
            datos += trozo["data"]
    return bytes(datos)


def _audio_edge(texto: str, rol: str) -> bytes:
    voz, velocidad, tono = VOCES.get(rol, VOCES["docente"])
    datos = asyncio.run(
        asyncio.wait_for(_sintetizar_edge(texto, voz, velocidad, tono), timeout=40)
    )
    if not datos:
        raise RuntimeError("Audio vacío")
    return datos


def _audio_gtts(texto: str) -> bytes:
    buffer = io.BytesIO()
    gTTS(text=texto, lang="es", slow=False).write_to_fp(buffer)
    return buffer.getvalue()


def texto_a_audio(texto: str, rol: str = "docente") -> bytes:
    """Convierte texto a audio MP3 (bytes).

    Usa una voz neuronal natural (edge-tts); si no está disponible,
    recurre a gTTS para que Hunito nunca se quede sin voz.
    """
    limpio = limpiar_para_voz(texto)
    if not limpio:
        raise HunitoError("No hay texto para convertir en audio.")
    try:
        return _audio_edge(limpio, rol)
    except Exception:
        pass
    try:
        return _audio_gtts(limpio)
    except Exception:
        raise HunitoError("No pude generar el audio esta vez.")