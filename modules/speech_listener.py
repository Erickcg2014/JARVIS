"""
speech_listener.py — Reconocimiento de voz con wake word "Jarvis".

Comandos disponibles:
    Saludos:
        "Jarvis buenos días / buenas tardes / buenas noches"

    Consulta calendario:
        "Jarvis ¿qué tengo hoy?"
        "Jarvis ¿qué tengo mañana?"
        "Jarvis ¿qué tengo el 25 de mayo?"

    Agendar:
        "Jarvis agenda una tarea"
        "Jarvis crear evento"
        → inicia flujo de confirmación paso a paso

    Control:
        "Jarvis para / silencio"
        "Jarvis gracias"

Requiere: pip install SpeechRecognition pyaudio
"""

import threading
import time
import speech_recognition as sr
import random


from modules.config import nombre_completo, tratamiento, nombre
from modules.date_parser import (
    parse_fecha, parse_hora,
    fecha_a_texto, hora_a_texto,
)


#  Constantes de saludo

def _saludo_hora() -> str:
    h = time.localtime().tm_hour
    if 5 <= h < 12:   return "buenos días"
    if 12 <= h < 19:  return "buenas tardes"
    return "buenas noches"


def _build_saludos():
    return {
        "buenos días":   f"¡Buenos días, {nombre_completo}! Espero que haya descansado bien.",
        "buenos dias":   f"¡Buenos días, {nombre_completo}! Espero que haya descansado bien.",
        "buenas días":   f"¡Buenos días, {nombre_completo}! Espero que haya descansado bien.",
        "buenas tardes": f"¡Buenas tardes, {nombre_completo}! Espero que su día vaya excelente.",
        "buenas noches": f"¡Buenas noches, {nombre_completo}! ¿Cómo estuvo su día?",
    }

SALUDOS = _build_saludos()
PREGUNTA_AYUDA = f"¿En qué puedo ayudarle, {tratamiento}?"


#  Estados del flujo de agendado
AGENDA_IDLE    = "idle"
AGENDA_OFERTA  = "ofreciendo_agendar"   
AGENDA_FECHA   = "esperando_fecha"
AGENDA_HORA    = "esperando_hora"
AGENDA_TITULO  = "esperando_titulo"
AGENDA_DESC    = "esperando_descripcion"
AGENDA_CONFIRMA = "confirmando_todo"


class SpeechListener:
    def __init__(self, voz, ws_server=None, on_command=None):
        """
        voz:        instancia de VoiceEngine
        ws_server:  instancia de JarvisWSServer (opcional)
        on_command: callback(str) para comandos no reconocidos internamente
        """
        self.voz        = voz
        self.ws         = ws_server
        self.on_command = on_command

        self.recognizer = sr.Recognizer()
        self.recognizer.pause_threshold        = 0.8
        self.recognizer.dynamic_energy_threshold = True

        self._running      = False
        self._active_mode  = False
        self._active_timer = None
        self._thread       = None
        self._muted        = False  
        # Estado del flujo de agendado
        self._agenda_state = AGENDA_IDLE
        self._agenda_data  = {}   

    #  Arranque / parada 
    def start(self):
        self._running = True
        self._thread  = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        print("  [speech] Escucha activa. Di 'Jarvis' para activar.")

    def stop(self):
        self._running = False

    def mute(self):
        self._muted = True

    def unmute(self):
        self._muted = False

    def _loop(self):
        with sr.Microphone() as source:
            print("  [speech] Calibrando ruido ambiente (2 s)…")
            self.recognizer.adjust_for_ambient_noise(source, duration=2)
            print("  [speech] Listo.")

            while self._running:
                try:
                    audio = self.recognizer.listen(
                        source, timeout=3, phrase_time_limit=8
                    )
                    threading.Thread(
                        target=self._procesar, args=(audio,), daemon=True
                    ).start()
                except sr.WaitTimeoutError:
                    continue
                except Exception as e:
                    print(f"  [speech] Error: {e}")
                    time.sleep(1)

    #  Procesa audio → texto → acción 
    def _procesar(self, audio):
        try:
            texto = self.recognizer.recognize_google(
                audio, language="es-ES"
            ).lower().strip()
        except sr.UnknownValueError:
            return
        except sr.RequestError as e:
            print(f"  [speech] Error Google: {e}")
            return

        print(f"  [speech] «{texto}»")

        if self._muted:
            return

        if self._agenda_state != AGENDA_IDLE:
            self._flujo_agendado(texto)
            return

        if "jarvis" not in texto:
            if self._active_mode:
                self._manejar_comando(texto)
            return

        idx     = texto.find("jarvis")
        despues = texto[idx + len("jarvis"):].strip().lstrip(",. ")

        if despues:
            self._manejar_comando(despues)
        else:
            self._activar_escucha()

    #  Router de comandos 
    def _manejar_comando(self, cmd: str):
        self._cancelar_timer()
        self._active_mode = False

        # ¿Cómo estás?
        if any(p in cmd for p in ["cómo estás", "como estas", "cómo te encuentras",
                                "qué tal estás", "todo bien"]):
            self._responder_estado()
            return

        # 1. Saludos
        for frase, respuesta in SALUDOS.items():
            if frase in cmd:
                self._responder_saludo(respuesta)
                return
        if any(w in cmd for w in ["buenos", "buenas", "buen"]):
            s = _saludo_hora()
            self._responder_saludo(SALUDOS.get(s, f"¡{s.capitalize()}, {nombre_completo}!"))
            return

        # 2. Consulta calendario — hoy
        if any(p in cmd for p in ["qué tengo hoy", "que tengo hoy",
                                   "qué tengo para hoy", "que tengo para hoy",
                                   "eventos hoy", "agenda hoy",
                                   "qué hay hoy", "que hay hoy"]):
            self._consultar_hoy()
            return

        # 3. Consulta calendario — mañana
        if any(p in cmd for p in ["qué tengo mañana", "que tengo mañana",
                                   "eventos mañana", "agenda mañana",
                                   "qué hay mañana", "que hay manana"]):
            self._consultar_manana()
            return

        # 4. Consulta calendario — fecha específica
        if any(p in cmd for p in ["qué tengo el", "que tengo el",
                                   "eventos del", "qué hay el", "que hay el"]):
            self._consultar_fecha(cmd)
            return

        # 5. Iniciar agendado
        if any(p in cmd for p in ["agenda", "agendar", "crear evento",
                                   "nuevo evento", "añadir evento",
                                   "programar", "anotar"]):
            self._iniciar_agendado()
            return

        # 6. Control básico
        if any(w in cmd for w in ["para", "detente", "stop", "silencio"]):
            self.voz.speak("Entendido, señor.")
            self._emit_status("En espera…")
            return

        if any(w in cmd for w in ["gracias", "muchas gracias"]):
            self.voz.speak(f"Con mucho gusto, {nombre_completo}.")
            self._emit_status("En espera…")
            return

        # 7. Desconocido → handler externo
        if self.on_command:
            threading.Thread(
                target=self.on_command, args=(cmd,), daemon=True
            ).start()
        else:
            self.voz.speak(
                f"Esa función no está disponible, {nombre_completo}."
            )
            self._emit_status("En espera…")

    def _responder_estado(self):
        respuestas = [
            "Todo en orden, señor Erick. Sistemas operando al cien por ciento, listo para ayudarle.",
            "Funcionando perfectamente, señor. Mis procesos están activos y a su disposición.",
            "Excelente, señor. Sin novedades en los sistemas. ¿En qué le puedo ayudar?",
            "Todo bajo control, señor Erick. Listo y en espera de sus instrucciones.",
        ]
        respuesta = random.choice(respuestas)
        self._emit_status(respuesta)
        self.voz.speak(respuesta)
        self._emit_status("En espera…")
    
    def _consultar_hoy(self):
        self._emit_status("Consultando calendario…")
        self.voz.speak("Un momento, señor. Consultando su agenda de hoy.")
        threading.Thread(target=self._leer_eventos_hoy, daemon=True).start()

    def _leer_eventos_hoy(self):
        from datetime import date
        try:
            from modules.calendar_manager import get_events_today, eventos_a_texto
            eventos = get_events_today()
            fecha   = date.today()
            texto   = eventos_a_texto(eventos, fecha)
        except Exception as e:
            print(f"  [calendar] Error: {e}")
            self.voz.speak("Hubo un problema al consultar el calendario, señor.")
            self._emit_status("En espera…")
            return
        self._emit_status(texto[:80] + "…" if len(texto) > 80 else texto)
        self.voz.speak(texto)
        if not eventos:
            self._ofrecer_agendar(fecha)
        else:
            self._emit_status("En espera…")

    def _consultar_manana(self):
        self._emit_status("Consultando calendario…")
        self.voz.speak("Un momento, señor. Consultando su agenda de mañana.")
        threading.Thread(target=self._leer_eventos_manana, daemon=True).start()

    def _leer_eventos_manana(self):
        from datetime import date, timedelta
        try:
            from modules.calendar_manager import get_events_tomorrow, eventos_a_texto
            manana  = date.today() + timedelta(days=1)
            eventos = get_events_tomorrow()
            texto   = eventos_a_texto(eventos, manana)
        except Exception as e:
            print(f"  [calendar] Error: {e}")
            self.voz.speak("Hubo un problema al consultar el calendario, señor.")
            self._emit_status("En espera…")
            return
        self.voz.speak(texto)
        if not eventos:
            self._ofrecer_agendar(manana)
        else:
            self._emit_status("En espera…")

    def _consultar_fecha(self, cmd: str):
        fecha = parse_fecha(cmd)
        if fecha is None:
            self.voz.speak(
                "No entendí la fecha, señor. Por favor diga el día y el mes, "
                "por ejemplo: veinte de junio."
            )
            return
        self._emit_status(f"Consultando {fecha_a_texto(fecha)}…")
        self.voz.speak(
            f"Un momento. Consultando su agenda del {fecha_a_texto(fecha)}."
        )
        threading.Thread(
            target=self._leer_eventos_fecha, args=(fecha,), daemon=True
        ).start()

    def _leer_eventos_fecha(self, fecha):
        try:
            from modules.calendar_manager import get_events, eventos_a_texto
            eventos = get_events(fecha)
            texto   = eventos_a_texto(eventos, fecha)
        except Exception as e:
            print(f"  [calendar] Error: {e}")
            self.voz.speak("Hubo un problema al consultar el calendario, señor.")
            self._emit_status("En espera…")
            return
        self.voz.speak(texto)
        if not eventos:
            self._ofrecer_agendar(fecha)
        else:
            self._emit_status("En espera…")

    def _ofrecer_agendar(self, fecha):
        self._agenda_state = AGENDA_OFERTA
        self._agenda_data  = {"fecha": fecha}
        fecha_txt = fecha_a_texto(fecha)
        self._emit_status(f"¿Agendar algo para {fecha_txt}?")
        self.voz.speak(f"¿Desea agendar algo para {fecha_txt}? Diga sí o no.")

    #  Flujo de agendado — máquina de estados 

    def _iniciar_agendado(self):
        self._agenda_state = AGENDA_FECHA
        self._agenda_data  = {}
        self._emit_status("Agendando evento…")
        self.voz.speak(
            f"Perfecto, {nombre_completo}. Vamos a agendar un nuevo evento. "
            "¿Para qué fecha? Puede decir hoy, mañana, o el día y mes, "
            "por ejemplo: veinticinco de mayo."
        )

    def _flujo_agendado(self, texto: str):
        # Comando para cancelar en cualquier momento
        if any(w in texto for w in ["cancelar", "cancel", "olvida", "olvidar", "detente"]):
            self._agenda_state = AGENDA_IDLE
            self._agenda_data  = {}
            self.voz.speak(f"Agendado cancelado, {tratamiento}.")
            self._emit_status("En espera…")
            return

        estado = self._agenda_state

        # Oferta de agendar (si no encuentra eventos) 
        if estado == AGENDA_OFERTA:
            if _es_si(texto):
                self._agenda_state = AGENDA_HORA
                self._emit_status("Agendando evento…")
                self.voz.speak(
                    "Perfecto. ¿A qué hora? Por ejemplo: tres de la tarde, "
                    "diez de la mañana, o diga sin hora si es todo el día."
                )
            else:
                self._agenda_state = AGENDA_IDLE
                self._agenda_data  = {}
                self.voz.speak(f"Está bien, {tratamiento}. Que tenga un excelente día.")
                self._emit_status("En espera…")
            return

        # Esperando fecha 
        if estado == AGENDA_FECHA:
            fecha = parse_fecha(texto)
            if fecha is None:
                self.voz.speak(
                    "No entendí la fecha. Por favor diga el día y mes, "
                    "por ejemplo: quince de junio."
                )
                return
            fecha_txt = fecha_a_texto(fecha)
            self._agenda_data["fecha"] = fecha
            self.voz.speak(
                f"La fecha es {fecha_txt}. ¿Es correcto? Diga sí o no."
            )
            self._agenda_state = f"confirm_{AGENDA_FECHA}"
            return

        if estado == f"confirm_{AGENDA_FECHA}":
            if _es_si(texto):
                self._agenda_state = AGENDA_HORA
                self.voz.speak(
                    "Perfecto. ¿A qué hora? Por ejemplo: tres de la tarde, "
                    "diez de la mañana, o diga sin hora si es un evento de todo el día."
                )
            else:
                self._agenda_state = AGENDA_FECHA
                self.voz.speak(
                    "Entendido. ¿Para qué fecha entonces?"
                )
            return

        # Esperando hora 
        if estado == AGENDA_HORA:
            if any(w in texto for w in ["sin hora", "todo el día", "todo el dia",
                                         "sin hora específica", "día completo"]):
                self._agenda_data["hora"] = None
                self.voz.speak(
                    "Evento de todo el día. ¿Cuál es el título del evento?"
                )
                self._agenda_state = AGENDA_TITULO
                return

            hora = parse_hora(texto)
            if hora is None:
                self.voz.speak(
                    "No entendí la hora. Diga por ejemplo: "
                    "tres de la tarde, diez de la mañana, o nueve y media."
                )
                return
            hora_txt = hora_a_texto(hora)
            self._agenda_data["hora"] = hora
            self.voz.speak(
                f"La hora es {hora_txt}. ¿Es correcto? Diga sí o no."
            )
            self._agenda_state = f"confirm_{AGENDA_HORA}"
            return

        if estado == f"confirm_{AGENDA_HORA}":
            if _es_si(texto):
                self._agenda_state = AGENDA_TITULO
                self.voz.speak("¿Cuál es el título del evento?")
            else:
                self._agenda_state = AGENDA_HORA
                self.voz.speak("Entendido. ¿A qué hora entonces?")
            return

        # Esperando título 
        if estado == AGENDA_TITULO:
            titulo = texto.strip().capitalize()
            self._agenda_data["titulo"] = titulo
            self.voz.speak(
                f"El título es: {titulo}. ¿Es correcto? Diga sí o no."
            )
            self._agenda_state = f"confirm_{AGENDA_TITULO}"
            return

        if estado == f"confirm_{AGENDA_TITULO}":
            if _es_si(texto):
                self._agenda_state = AGENDA_DESC
                self.voz.speak(
                    "¿Desea agregar una descripción? "
                    "Dígala o diga sin descripción para omitir."
                )
            else:
                self._agenda_state = AGENDA_TITULO
                self.voz.speak("Entendido. ¿Cuál es el título entonces?")
            return

        # Esperando descripción 
        if estado == AGENDA_DESC:
            if any(w in texto for w in ["sin descripción", "sin descripcion",
                                         "no", "nada", "omitir", "sin nota"]):
                self._agenda_data["descripcion"] = ""
            else:
                self._agenda_data["descripcion"] = texto.strip().capitalize()

            desc = self._agenda_data["descripcion"]
            if desc:
                self.voz.speak(
                    f"La descripción es: {desc}. ¿Es correcto? Diga sí o no."
                )
                self._agenda_state = f"confirm_{AGENDA_DESC}"
            else:
                self._agenda_state = AGENDA_CONFIRMA
                self._confirmar_resumen()
            return

        if estado == f"confirm_{AGENDA_DESC}":
            if _es_si(texto):
                self._agenda_state = AGENDA_CONFIRMA
                self._confirmar_resumen()
            else:
                self._agenda_state = AGENDA_DESC
                self.voz.speak("Entendido. ¿Cuál es la descripción entonces?")
            return

        # Confirmación final 
        if estado == AGENDA_CONFIRMA:
            if _es_si(texto):
                threading.Thread(
                    target=self._guardar_evento, daemon=True
                ).start()
            else:
                self._agenda_state = AGENDA_IDLE
                self._agenda_data  = {}
                self.voz.speak(
                    f"Entendido, {tratamiento}. El evento no fue guardado. Puede iniciar el proceso nuevamente cuando guste."
                )
                self._emit_status("En espera…")
            return

    def _confirmar_resumen(self):
        """Lee el resumen completo antes de guardar."""
        d     = self._agenda_data
        fecha = fecha_a_texto(d["fecha"])
        hora  = hora_a_texto(d["hora"]) if d.get("hora") else "todo el día"
        titulo = d.get("titulo", "sin título")
        desc   = d.get("descripcion", "")

        resumen = (
            f"Resumen del evento: {titulo}, "
            f"el {fecha}, a las {hora}."
        )
        if desc:
            resumen += f" Descripción: {desc}."
        resumen += " ¿Confirma que desea guardar? Diga sí o no."

        self._emit_status("Confirmando evento…")
        self.voz.speak(resumen)

    def _guardar_evento(self):
        d = self._agenda_data
        self._emit_status("Guardando en Google Calendar…")
        self.voz.speak(f"Un momento, {tratamiento}. Guardando el evento en su calendario.")

        try:
            from modules.calendar_manager import create_event
            exito = create_event(
                titulo      = d.get("titulo", "Evento"),
                fecha       = d["fecha"],
                hora        = d.get("hora"),
                descripcion = d.get("descripcion", ""),
            )
        except Exception as e:
            print(f"  [calendar] Error al guardar: {e}")
            exito = False

        self._agenda_state = AGENDA_IDLE
        self._agenda_data  = {}

        if exito:
            self.voz.speak(
                f"Listo, {nombre_completo}. El evento ha sido guardado exitosamente en su calendario."
            )
        else:
            self.voz.speak(
                f"Lo siento, {tratamiento}. Hubo un problema al guardar el evento. Verifique la conexión e intente nuevamente."
            )
        self._emit_status("En espera…")

    #  Modo escucha activa 

    def _activar_escucha(self):
        self._active_mode = True
        self._emit_status("Escuchando comando…")
        self.voz.speak(PREGUNTA_AYUDA)
        self._cancelar_timer()
        self._active_timer = threading.Timer(8.0, self._desactivar_escucha)
        self._active_timer.start()

    def _desactivar_escucha(self):
        if self._active_mode:
            self._active_mode = False
            self._emit_status("En espera…")

    def _cancelar_timer(self):
        if self._active_timer and self._active_timer.is_alive():
            self._active_timer.cancel()

    #  Respuesta a saludo 

    def _responder_saludo(self, respuesta: str):
        self._emit_status(respuesta)
        self.voz.speak(respuesta)
        time.sleep(0.3)
        self.voz.speak(PREGUNTA_AYUDA)
        self._emit_status("En espera…")

    def _emit_status(self, texto: str):
        if self.ws:
            self.ws.emit("status", text=texto)

def _es_si(texto: str) -> bool:
    """Retorna True si el texto indica confirmación."""
    return any(w in texto for w in [
        "sí", "si", "correcto", "exacto", "así es", "así",
        "confirmar", "confirmo", "dale", "ok", "okay", "claro",
        "afirmativo", "efectivamente", "por supuesto",
    ])