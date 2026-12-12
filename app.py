"""Hunito – asistente educativo con identidad Caral."""
import hashlib
import uuid
from html import escape

import streamlit as st

from prompts import construir_prompt_sistema
from utils import (
    HunitoError,
    cargar_css,
    generar_respuesta,
    hora_actual,
    imagen_a_base64,
    obtener_cliente,
    ruta_avatar,
    saludo_por_hora,
    texto_a_audio,
    transcribir_audio,
)

st.set_page_config(
    page_title="Hunito", page_icon="🌀", layout="centered",
    initial_sidebar_state="expanded",
)
cargar_css("styles.css")

# ------------------------------------------------------------------ Constantes
AVATAR_HUNITO = ruta_avatar()
AVATARES_USUARIO = {"docente": "👩🏽‍🏫", "estudiante": "🧒🏽"}
MARCA_USUARIO = '<span class="msg-user"></span>'  # permite estilizar la burbuja del usuario

MODOS = {"docente": "Docente", "estudiante": "Estudiante"}
ROL_DESDE_MODO = {v: k for k, v in MODOS.items()}

LOGO_SVG = (
    '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fff" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M12 12m-1 0a1 1 0 1 0 2 0a1 1 0 1 0-2 0"/>'
    '<path d="M12 8.5a3.5 3.5 0 1 1-3.5 3.5"/><path d="M12 5a7 7 0 1 1-7 7"/>'
    '<path d="M12 2a10 10 0 1 1-10 10"/></svg>'
)

# (título, subtítulo, pregunta que se envía)
SUGERENCIAS = {
    "docente": [
        ("Una actividad creativa", "para aprender sobre Caral",
         "Propón una actividad creativa para aprender sobre Caral en primaria."),
        ("Explícame fácil", "¿cómo crecen las plantas?",
         "Explícame de forma fácil cómo crecen las plantas, para enseñarlo en primaria."),
        ("Ayúdame a preparar", "una clase divertida de matemáticas",
         "Ayúdame a preparar una clase divertida de matemáticas para primaria."),
    ],
    "estudiante": [
        ("Descubre Caral", "¿quiénes vivían allí?", "¿Quiénes vivían en Caral?"),
        ("Explícame fácil", "¿cómo crecen las plantas?", "¿Cómo crecen las plantas?"),
        ("Un reto divertido", "con números y mucha lógica", "Ponme un reto divertido de matemáticas."),
    ],
}

# (emoji, título, subtítulo, pregunta)
RECURSOS = [
    ("📋", "Plan de sesión", "objetivo, materiales y pasos",
     "Crea un plan de sesión de 45 minutos para primaria con objetivo, materiales, desarrollo, cierre y evaluación. Pregúntame el tema si hace falta."),
    ("🏺", "Actividad sobre Caral", "para trabajar en grupo",
     "Diseña una actividad grupal para que niños de primaria aprendan sobre la civilización Caral."),
    ("✅", "Rúbrica de evaluación", "criterios claros y sencillos",
     "Crea una rúbrica sencilla de evaluación para una exposición oral en primaria."),
    ("📝", "Ficha de trabajo", "ejercicios listos para imprimir",
     "Crea una ficha de trabajo con 6 ejercicios variados para primaria. Pregúntame el tema y el grado."),
    ("🎲", "Juego de repaso", "para cerrar la clase",
     "Propón un juego de repaso divertido de 10 minutos para cerrar una clase de primaria."),
    ("🤝", "Adaptaciones inclusivas", "para distintos ritmos",
     "Dame ideas de adaptaciones para atender distintos ritmos de aprendizaje en una clase de primaria."),
]


# ------------------------------------------------------------------ Estado
def inicializar_estado() -> None:
    defaults = {
        "rol": None,             # rol confirmado: "docente" | "estudiante"
        "rol_pendiente": None,   # rol elegido, falta el nombre
        "nombre": "",
        "vista": "chat",         # "chat" | "conversaciones" | "recursos"
        "messages": [],          # historial para la API (incluye el system)
        "audios": {},            # {índice_del_mensaje: bytes mp3}
        "conv_id": None,
        "historial": [],         # conversaciones guardadas
        "ultimo_audio": None,    # hash de la última grabación procesada
    }
    for clave, valor in defaults.items():
        st.session_state.setdefault(clave, valor)


def nuevo_historial() -> list[dict]:
    prompt = construir_prompt_sistema(st.session_state.rol, st.session_state.nombre)
    return [{"role": "system", "content": prompt}]


def iniciar_sesion(rol: str, nombre: str) -> None:
    st.session_state.rol = rol
    st.session_state.nombre = nombre
    st.session_state.messages = nuevo_historial()
    st.session_state.audios = {}
    st.session_state.conv_id = uuid.uuid4().hex
    st.session_state.vista = "chat"
    st.session_state.modo_toggle = MODOS[rol]


def reiniciar_sesion() -> None:
    st.session_state.clear()


def hay_mensajes() -> bool:
    return any(m["role"] == "user" for m in st.session_state.messages)


def guardar_conversacion_actual() -> None:
    """Guarda (o actualiza) la conversación actual en 'Mis conversaciones'."""
    if not hay_mensajes():
        return
    primera = next(m["content"] for m in st.session_state.messages if m["role"] == "user")
    titulo = primera if len(primera) <= 45 else primera[:45].rstrip() + "…"
    entrada = {
        "id": st.session_state.conv_id,
        "titulo": titulo,
        "messages": list(st.session_state.messages),
        "audios": dict(st.session_state.audios),
    }
    for i, conv in enumerate(st.session_state.historial):
        if conv["id"] == entrada["id"]:
            st.session_state.historial[i] = entrada
            return
    st.session_state.historial.append(entrada)


def _conversacion_vacia() -> None:
    st.session_state.messages = nuevo_historial()
    st.session_state.audios = {}
    st.session_state.conv_id = uuid.uuid4().hex


def nueva_conversacion() -> None:
    guardar_conversacion_actual()
    _conversacion_vacia()
    st.session_state.vista = "chat"


def abrir_conversacion(conv_id: str) -> None:
    guardar_conversacion_actual()
    for conv in st.session_state.historial:
        if conv["id"] == conv_id:
            mensajes = list(conv["messages"])
            mensajes[0] = nuevo_historial()[0]  # system prompt del modo actual
            st.session_state.messages = mensajes
            st.session_state.audios = dict(conv["audios"])
            st.session_state.conv_id = conv["id"]
            break
    st.session_state.vista = "chat"


def eliminar_conversacion(conv_id: str) -> None:
    st.session_state.historial = [c for c in st.session_state.historial if c["id"] != conv_id]
    if conv_id == st.session_state.conv_id:
        _conversacion_vacia()


def cambiar_modo() -> None:
    """Callback del selector Docente / Estudiante del sidebar."""
    etiqueta = st.session_state.get("modo_toggle")
    if etiqueta is None:  # si pulsan el activo, se mantiene
        st.session_state.modo_toggle = MODOS[st.session_state.rol]
        return
    rol = ROL_DESDE_MODO[etiqueta]
    if rol != st.session_state.rol:
        st.session_state.rol = rol
        if st.session_state.messages:
            st.session_state.messages[0] = nuevo_historial()[0]


# ------------------------------------------------------- Pantalla de bienvenida
def pantalla_bienvenida() -> None:
    # El sidebar debe existir desde la primera carga para que luego aparezca
    # expandido; mientras no se elija quién eres, se mantiene oculto con CSS.
    st.sidebar.markdown("<div></div>", unsafe_allow_html=True)
    st.markdown(
        "<style>[data-testid='stSidebar'], [data-testid='stSidebarCollapsedControl'], "
        "[data-testid='stExpandSidebarButton']{display:none !important}</style>",
        unsafe_allow_html=True,
    )
    st.markdown(
        f"""
        <div class="welcome-card">
            <div class="welcome-logo">{LOGO_SVG}</div>
            <h1>¡Bienvenido a Hunito!</h1>
            <p>IA que te ayudará a aprender</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.rol_pendiente is None:
        st.markdown('<p class="welcome-question">¿Quién eres?</p>', unsafe_allow_html=True)
        col1, col2 = st.columns(2)
        if col1.button("👩🏽‍🏫  Soy docente", type="primary", use_container_width=True, key="rol_docente"):
            st.session_state.rol_pendiente = "docente"
            st.rerun()
        if col2.button("🧒🏽  Soy alumno", type="primary", use_container_width=True, key="rol_alumno"):
            st.session_state.rol_pendiente = "estudiante"
            st.rerun()
        return

    rol = st.session_state.rol_pendiente
    pregunta = "¿Cómo te llamas, profe?" if rol == "docente" else "¿Cómo te llamas?"
    st.markdown(f'<p class="welcome-question">{pregunta}</p>', unsafe_allow_html=True)
    with st.form("form_nombre"):
        nombre = st.text_input(
            "Tu nombre", max_chars=30, placeholder="Escribe tu nombre aquí",
            label_visibility="collapsed",
        )
        comenzar = st.form_submit_button("Comenzar  →", type="primary", use_container_width=True)

    if comenzar:
        nombre = " ".join(nombre.split())
        if not nombre:
            st.warning("Escribe tu nombre para continuar 🙂")
        else:
            iniciar_sesion(rol, nombre)
            st.rerun()

    if st.button("← Volver", key="volver"):
        st.session_state.rol_pendiente = None
        st.rerun()


# ------------------------------------------------------------------ Sidebar
def barra_lateral() -> None:
    nombre = st.session_state.nombre
    partes = nombre.split()
    iniciales = "".join(p[0] for p in partes[:2]).upper() or "?"

    with st.sidebar:
        st.markdown(
            f"""
            <div class="sb-brand">
                <div class="sb-logo">{LOGO_SVG}</div>
                <div>
                    <div class="sb-nombre">Hunito</div>
                    <div class="sb-sub">APRENDE Y CREA</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.button("Nueva conversación", icon=":material/add:", type="primary",
                     use_container_width=True, key="nav_nueva"):
            nueva_conversacion()
            st.rerun()
        if st.button("Mis conversaciones", icon=":material/chat_bubble_outline:",
                     use_container_width=True, key="nav_conv"):
            st.session_state.vista = "conversaciones"
            st.rerun()
        if st.button("Recursos para clase", icon=":material/menu_book:",
                     use_container_width=True, key="nav_rec"):
            st.session_state.vista = "recursos"
            st.rerun()

        st.markdown('<p class="sidebar-label">TU ESPACIO</p>', unsafe_allow_html=True)
        if st.session_state.get("modo_toggle") is None:
            st.session_state.modo_toggle = MODOS[st.session_state.rol]
        st.segmented_control(
            "Modo", list(MODOS.values()), key="modo_toggle",
            on_change=cambiar_modo, label_visibility="collapsed",
        )

        st.markdown('<div class="sb-espacio"></div>', unsafe_allow_html=True)
        st.markdown(
            f"""
            <div class="sb-user">
                <div class="sb-avatar">{escape(iniciales)}</div>
                <div>
                    <div class="sb-user-nombre">{escape(nombre)}</div>
                    <div class="sb-user-modo">Modo {MODOS[st.session_state.rol].lower()}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button("Cambiar de usuario", icon=":material/logout:", key="nav_salir",
                     use_container_width=True):
            reiniciar_sesion()
            st.rerun()


# ------------------------------------------------------------------ Vistas
def titulo_vista(titulo: str, subtitulo: str) -> None:
    st.markdown(
        f'<div class="vista-titulo">{titulo}</div><div class="vista-sub">{subtitulo}</div>',
        unsafe_allow_html=True,
    )


def mostrar_banner() -> None:
    nombre = escape(st.session_state.nombre)  # evita inyectar HTML
    banner = imagen_a_base64("hunito_banner.png")
    imagen = f'<img class="banner-img" src="{banner}" alt="Hunito">' if banner else ""
    st.markdown(
        f"""
        <div class="banner-bienvenida">
            <div class="banner-tag">● GUÍA CARAL DIGITAL</div>
            <h1>{saludo_por_hora()}, {nombre}!</h1>
            <p class="banner-subtitulo">Soy Hunito, tu compañero para descubrir, crear y aprender juntos.</p>
            {imagen}
        </div>
        """,
        unsafe_allow_html=True,
    )


def mostrar_historial() -> None:
    for i, msg in enumerate(st.session_state.messages):
        if msg["role"] == "system":
            continue
        es_usuario = msg["role"] == "user"
        avatar = AVATARES_USUARIO[st.session_state.rol] if es_usuario else AVATAR_HUNITO
        with st.chat_message(msg["role"], avatar=avatar):
            if es_usuario:
                st.markdown(MARCA_USUARIO, unsafe_allow_html=True)
            st.markdown(msg["content"])
            if i in st.session_state.audios:
                st.audio(st.session_state.audios[i], format="audio/mp3")


def mostrar_inicio_chat() -> None:
    """Saludo de Hunito + tarjetas de sugerencias (solo en conversación vacía)."""
    nombre = st.session_state.nombre
    if st.session_state.rol == "docente":
        texto = (f"¡Hola, {nombre}! Soy **Hunito**, tu guía Caral digital. Puedo ayudarte a preparar "
                 "una clase, explicar algo difícil de forma sencilla o inventar una actividad "
                 "divertida. ¿Por dónde empezamos?")
    else:
        texto = (f"¡Hola, {nombre}! Soy **Hunito**, tu guía Caral digital. Puedo explicarte cosas "
                 "con ejemplos, ponerte retos y ayudarte a descubrir la historia de Caral. "
                 "¿Qué quieres aprender hoy?")

    with st.chat_message("assistant", avatar=AVATAR_HUNITO):
        st.markdown(texto)
        st.markdown(f'<span class="hora">{hora_actual()}</span>', unsafe_allow_html=True)

    st.markdown('<p class="seccion-titulo">PUEDES PREGUNTARME</p>', unsafe_allow_html=True)
    columnas = st.columns(3)
    for i, (titulo, sub, pregunta) in enumerate(SUGERENCIAS[st.session_state.rol]):
        if columnas[i].button(f"**{titulo}**\n{sub}", key=f"sug_{i}", use_container_width=True):
            st.session_state.prompt_pendiente = pregunta
            st.rerun()


def responder(prompt: str, zona=None) -> None:
    """Envía la pregunta, muestra la respuesta y genera el audio."""
    if zona is not None:
        zona.empty()  # quita el saludo y las sugerencias
    client = obtener_cliente()
    avatar_usuario = AVATARES_USUARIO[st.session_state.rol]

    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar=avatar_usuario):
        st.markdown(MARCA_USUARIO, unsafe_allow_html=True)
        st.markdown(prompt)

    with st.chat_message("assistant", avatar=AVATAR_HUNITO):
        with st.spinner("Hunito está pensando..."):
            try:
                texto = generar_respuesta(client, st.session_state.messages)
            except HunitoError as e:
                st.session_state.messages.pop()  # mantiene el historial consistente
                st.error(str(e))
                return

        st.markdown(texto)
        st.session_state.messages.append({"role": "assistant", "content": texto})
        indice = len(st.session_state.messages) - 1

        try:
            audio = texto_a_audio(texto, st.session_state.rol)
            st.session_state.audios[indice] = audio
            st.audio(audio, format="audio/mp3")
        except HunitoError:
            st.caption("No pude generar el audio esta vez, pero puedes leer mi respuesta 🌀")


def entrada_por_voz(zona=None) -> None:
    """Tarjeta para grabar la pregunta; al terminar de grabar se envía sola."""
    with st.container(key="voz"):
        st.markdown(
            '<div class="voz-titulo">🎤 ¿Prefieres hablar?</div>'
            '<div class="voz-sub">Graba tu pregunta: al detener la grabación se envía a Hunito '
            'y te responde con texto y con voz.</div>',
            unsafe_allow_html=True,
        )
        audio_value = st.audio_input("Graba un mensaje", label_visibility="collapsed")

        if not audio_value:
            return
        datos = audio_value.getvalue()
        huella = hashlib.md5(datos).hexdigest()
        if huella == st.session_state.ultimo_audio:
            return  # ya procesada: evita repetirla en cada recarga
        st.session_state.ultimo_audio = huella

        with st.spinner("Transcribiendo..."):
            try:
                texto = transcribir_audio(obtener_cliente(), datos)
            except HunitoError as e:
                st.error(str(e))
                return
    responder(texto, zona)


def vista_chat() -> None:
    mostrar_banner()
    mostrar_historial()

    zona = st.empty()
    if not hay_mensajes():
        with zona.container():
            mostrar_inicio_chat()

    pendiente = st.session_state.pop("prompt_pendiente", None)
    if pendiente:
        responder(pendiente, zona)

    placeholder = (
        "Pregúntale algo a Hunito..." if st.session_state.rol == "docente"
        else "¿Qué quieres aprender hoy?"
    )
    if prompt := st.chat_input(placeholder):
        responder(prompt, zona)

    entrada_por_voz(zona)
    st.caption("Hunito puede equivocarse. Revisemos juntos la información importante.")


def vista_conversaciones() -> None:
    guardar_conversacion_actual()
    titulo_vista("Mis conversaciones", "Retoma una conversación anterior con Hunito.")

    historial = list(reversed(st.session_state.historial))
    if not historial:
        st.markdown(
            '<div class="vacio">Aún no tienes conversaciones guardadas.<br>'
            'Haz una pregunta a Hunito y aparecerá aquí 🌀</div>',
            unsafe_allow_html=True,
        )
        return

    for conv in historial:
        n = sum(1 for m in conv["messages"] if m["role"] != "system")
        actual = " · conversación actual" if conv["id"] == st.session_state.conv_id else ""
        col_abrir, col_borrar = st.columns([8, 1], vertical_alignment="center")
        if col_abrir.button(f"💬  **{conv['titulo']}**\n{n} mensajes{actual}",
                            key=f"abrir_{conv['id']}", use_container_width=True):
            abrir_conversacion(conv["id"])
            st.rerun()
        if col_borrar.button("🗑", key=f"borrar_{conv['id']}", help="Eliminar"):
            eliminar_conversacion(conv["id"])
            st.rerun()


def vista_recursos() -> None:
    titulo_vista("Recursos para clase", "Elige una idea y Hunito te ayuda a prepararla.")
    columnas = st.columns(2)
    for i, (emoji, titulo, sub, pregunta) in enumerate(RECURSOS):
        if columnas[i % 2].button(f"{emoji}  **{titulo}**\n{sub}", key=f"rec_{i}",
                                  use_container_width=True):
            st.session_state.prompt_pendiente = pregunta
            st.session_state.vista = "chat"
            st.rerun()


# ------------------------------------------------------------------ Main
def main() -> None:
    inicializar_estado()
    try:
        obtener_cliente()  # valida la API Key antes de mostrar nada
    except HunitoError as e:
        st.error(str(e))
        st.stop()

    if st.session_state.rol is None:
        pantalla_bienvenida()
        return

    barra_lateral()
    vista = st.session_state.vista
    if vista == "conversaciones":
        vista_conversaciones()
    elif vista == "recursos":
        vista_recursos()
    else:
        vista_chat()


main()