"""
backend/services/identidad.py — "Jarvis, preséntate"

Texto fijo (no pasa por la IA): responde al instante y siempre igual.
Está escrito para escucharse bien en voz alta, por eso no lleva emojis ni listas.
"""
import re

from .music_service import norm
from .voz_service import quitar_etiquetas

FRASES = {
    "presentate", "presentese", "quien eres", "que eres", "como te llamas", "como se llama",
    "que puedes hacer", "que sabes hacer", "cuales son tus funciones", "para que sirves", "quien es usted",
}
RELLENO = {"jarvis", "oye", "hola", "hey", "por", "favor", "porfa", "ahora", "ya", "a", "ver"}

# Versión para la voz: lleva [pausa breve] de Fish Audio.
# La que se muestra en el chat (PRESENTACION) es la misma sin etiquetas.
PRESENTACION_VOZ = (
    "Permítame presentarme. [pausa breve] Soy Jarvis, el asistente personal del señor Erick. "
    "Estoy aquí para ayudarle a cumplir sus objetivos, cuidar su tiempo y mantenerlo enfocado en lo que importa.\n\n"
    "Organizo su semana: armo el horario con su calendario de trabajo, le aviso antes de cada bloque y, si algo "
    "se retrasa, lo reacomodo para que un imprevisto no arruine el resto del día. Cada noche reviso con él "
    "cómo le fue, y los domingos le presento el plan de la semana.\n\n"
    "Llevo el control de sus metas: gimnasio, inglés, estudio, lectura y trabajo. Basta con que me diga "
    "«fui al gym» y queda registrado.\n\n"
    "En el computador abro sus aplicaciones y proyectos, trabajo con sus agentes de programación, grabo sus "
    "reuniones y redacto las actas. También le ayudo con las cuentas de la casa.\n\n"
    "Cada mañana le preparo la lectura bíblica, el Evangelio del día y una frase para empezar con buen ánimo; "
    "y cuando hace falta, pongo su música o la radio. Si no está frente al computador, lo acompaño por Telegram.\n\n"
    "[pausa breve] En resumen: el señor Erick pone la meta y yo me encargo de que no la pierda de vista.\n\n"
    "[pausa breve] Y por cierto, señor… ¿tenemos invitados observándonos?"
)
PRESENTACION = quitar_etiquetas(PRESENTACION_VOZ)

# Si ya hay invitados registrados en este momento, no se vuelve a preguntar.
CIERRE_PREGUNTA = "[pausa breve] Y por cierto, señor… ¿tenemos invitados observándonos?"
CIERRE_CON_INVITADOS = "[pausa breve] Es un placer tenerlos por aquí. Estoy a sus órdenes."


async def manejar(texto: str, origen: str = "pc") -> dict | None:
    # Solo si es la pregunta sola: "Jarvis, ¿qué puedes hacer?" sí; "¿qué puedes hacer con mi horario?" no
    resto = " ".join(p for p in norm(texto).split() if p not in RELLENO)
    if resto in FRASES:
        from . import personas_service
        if personas_service.modo_invitado():
            voz = PRESENTACION_VOZ.replace(CIERRE_PREGUNTA, CIERRE_CON_INVITADOS)
        else:
            voz = PRESENTACION_VOZ
            personas_service.esperar_invitados()
        return {"respuesta": re.sub(r"\n +", "\n", quitar_etiquetas(voz)), "voz": voz, "accion": None}
    return None