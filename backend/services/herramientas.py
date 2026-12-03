"""
backend/services/herramientas.py — Acciones que la IA puede ejecutar (tool use)

Claude decide cuándo usarlas. Si le faltan datos, primero pregunta; como la conversación
queda guardada, en el siguiente mensaje recuerda lo que ya le diste y ejecuta la acción.
"""
import json
import os
from datetime import date, timedelta

import httpx

from . import productividad_db as pdb
from . import objetivos_service as obj
from . import horario_service as horario

API = os.getenv("JARVIS_API_URL", "http://127.0.0.1:8000")

DIAS = {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6},
        "description": "Días de la semana que aplican: 0=lunes … 6=domingo. Omitir = todos."}

TOOLS = [
    {
        "name": "agente_programador",
        "description": "Encarga al AGENTE PROGRAMADOR (Claude Code en el PC del señor) que cambie el código de Jarvis: "
                       "para hacer algo que Jarvis todavía no sabe hacer, o para arreglar algo que falla. Trabaja en "
                       "una rama aparte y el señor aprueba con el botón «Aplicar» en Telegram (nada se aplica solo). "
                       "Úsala SOLO después de que el señor diga que sí (o si él lo pide directamente). En 'tarea' "
                       "describe con detalle qué debe hacer Jarvis, con ejemplos de frases del señor y lo esperado.",
        "input_schema": {"type": "object", "properties": {
            "tarea": {"type": "string", "description": "Qué debe implementar o arreglar, en detalle"}},
            "required": ["tarea"]},
    },
    {
        "name": "editar_horario",
        "description": "Ve o cambia el horario día a día del señor (el que se le presenta a las 8 p. m. y se guarda en "
                       "Google Calendar a las 10 p. m.). Primero usa accion='ver' con la fecha para conocer los ids. "
                       "Acciones:\n"
                       "- ver: lista del día (id, hora, título)\n"
                       "- agregar: actividad extraordinaria (fecha, hora HH:MM 24 h, minutos, titulo). Lo flexible que "
                       "choque se reacomoda solo; encima de algo fijo (misa, almuerzo, evento) NO se pone: te devuelve "
                       "otra hora para proponerle\n"
                       "- evento: «tengo un evento / compromiso / cita de X a Y» (fecha, hora inicio, hora_fin, titulo). "
                       "Queda fijo y CANCELA o corre lo que había en ese rato. Dos eventos no se cruzan\n"
                       "- mover: (id, hora y opcionalmente fecha) · renombrar: (id, titulo) · quitar: (id)\n"
                       "- quitar_trabajo: (fecha, parte = manana | tarde | todo) cuando dice que no tiene trabajo esa "
                       "parte del día; Jarvis rellena el espacio\n"
                       "- sin_trabajo: (fecha) día sin trabajo (permiso, cumpleaños, festivo no oficial)\n"
                       "- programar: (titulo de un objetivo, fecha) sin hora → devuelve opciones (ese día, en lugar "
                       "de otra actividad —dice si es recomendable— u otro día) para que el señor elija.\n"
                       "- plantilla: cambio PERMANENTE de una actividad que se repite cada semana (misa, aseo, gimnasio, "
                       "despertar, cama…): titulo = la actividad, dia = día de la semana si hay varias (0 lunes … 6 "
                       "domingo), y lo que cambia: hora (HH:MM 24 h), minutos, nuevo_titulo y/o dias. Úsala cuando "
                       "diga «siempre», «los jueves», «de ahora en adelante», «queda mejor a las…». NUNCA digas que "
                       "no puedes cambiar la plantilla: usa esta acción.\n"
                       "Responde al señor con las horas en formato 12 h (3:00 p. m.).",
        "input_schema": {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["ver", "agregar", "mover", "renombrar", "quitar", "quitar_trabajo",
                                                  "sin_trabajo", "programar", "plantilla", "evento"]},
            "hora_fin": {"type": "string", "description": "HH:MM en 24 h (acción evento)"},
            "dia": {"type": "integer", "description": "0 lunes … 6 domingo (acción plantilla)"},
            "dias": {"type": "array", "items": {"type": "integer"}, "description": "nuevos días (acción plantilla)"},
            "nuevo_titulo": {"type": "string"},
            "fecha": {"type": "string", "description": "AAAA-MM-DD"},
            "hora": {"type": "string", "description": "HH:MM en 24 h"},
            "minutos": {"type": "integer"},
            "titulo": {"type": "string"},
            "id": {"type": "integer"},
            "parte": {"type": "string", "enum": ["manana", "tarde", "todo"]}},
            "required": ["accion"]},
    },
    {
        "name": "crear_documento",
        "description": "Crea un Word (.docx) o un Excel (.xlsx) en Escritorio/Documentos Jarvis y lo abre. Word: "
                       "'contenido' en Markdown (# títulos, - viñetas, tablas con |). Excel: 'hojas' = "
                       "[{nombre, columnas:[...], filas:[[...], ...]}]. Para actas de reunión usa hacer_acta.",
        "input_schema": {"type": "object", "properties": {
            "tipo": {"type": "string", "enum": ["word", "excel"]},
            "titulo": {"type": "string"},
            "contenido": {"type": "string"},
            "hojas": {"type": "array", "items": {"type": "object"}},
        }, "required": ["tipo", "titulo"]},
    },
    {
        "name": "hacer_acta",
        "description": "Agente de actas: transcribe un audio de reunión con el proyecto Transcripciones y redacta el "
                       "acta en Word (Escritorio/ACTAS). 'audio' = parte del nombre del archivo (vacío = el más "
                       "reciente). Corre en segundo plano y avisa al terminar.",
        "input_schema": {"type": "object", "properties": {
            "audio": {"type": "string"}, "titulo": {"type": "string"}}},
    },
    {
        "name": "consultar_finanzas",
        "description": "Consulta el bot de finanzas de Erick (fuente de verdad). ruta: resumen (disponible, cuánto "
                       "puede gastar hoy, cuentas, tarjetas, alertas) · cuentas (cuenta opcional) · movimientos "
                       "(desde, hasta AAAA-MM-DD, categoria, cuenta, tipo, limite; máx. 92 días) · semana (desde) · "
                       "metas · analisis (mes AAAA-MM: presupuesto vs. real) · tarjetas · suscripciones (dias) · "
                       "recordatorios (dias, tipo=pago) · categorias. Usa el 'texto' que devuelve para responder y "
                       "los datos solo si la pregunta lo necesita. Montos en pesos colombianos.",
        "input_schema": {"type": "object", "properties": {
            "ruta": {"type": "string", "enum": ["resumen", "cuentas", "movimientos", "semana", "metas", "analisis",
                                                "tarjetas", "suscripciones", "recordatorios", "categorias"]},
            "cuenta": {"type": "string"}, "desde": {"type": "string"}, "hasta": {"type": "string"},
            "categoria": {"type": "string"}, "tipo": {"type": "string"}, "limite": {"type": "integer"},
            "mes": {"type": "string"}, "dias": {"type": "integer"},
        }, "required": ["ruta"]},
    },
    {
        "name": "registrar_movimiento",
        "description": "Prepara el registro de gastos/ingresos/ahorros/transferencias en el bot de finanzas. NO "
                       "escribe: muestra cómo se entendió y Erick confirma con «sí». Llena cada movimiento así: "
                       "{descripcion, monto (entero en pesos: '18 mil' = 18000), categoria (atajo: gustos, casa, "
                       "servicios, otros, donacion, imprevistos, tarjeta, pago, ingreso, seguridad, fondo, moto, "
                       "abono, prestaciones, inversion; transporte/gasolina → imprevistos), cuenta (bancolombia, "
                       "nequi, efectivo, ahorro, nu, tc bco; omitir = Bancolombia), fecha AAAA-MM-DD (omitir = hoy; "
                       "nunca futura), tipo (null salvo que lo diga)}. Transferencia: {tipo:'transferencia', origen, "
                       "destino, monto, nota}. Si falta el monto o no es claro, pregunta antes.",
        "input_schema": {"type": "object", "properties": {
            "movimientos": {"type": "array", "maxItems": 20, "items": {"type": "object"}},
        }, "required": ["movimientos"]},
    },
    {
        "name": "deshacer_movimiento_finanzas",
        "description": "Deshace lo último que se registró en finanzas DESDE JARVIS (pide confirmación). Solo funciona "
                       "si es el último lote guardado en el bot.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "plan_horario",
        "description": "Horario automático de la semana. acciones: 'resumen' (cómo va la semana), 'armar' (rehacer "
                       "el horario desde hoy, p. ej. tras un cambio grande), 'periodo' (vacaciones o descanso entre "
                       "'desde' y 'hasta', AAAA-MM-DD), 'quitar_periodo' (por 'desde'), 'tema' (cambiar el tema del "
                       "aprendizaje versátil, ej. finanzas), 'verificar' (lista de hoy para confirmar ✅/❌), "
                       "'calendario' (estado de la conexión con Google Calendar).",
        "input_schema": {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["resumen", "armar", "periodo", "quitar_periodo", "tema", "verificar",
                                                  "calendario"]},
            "desde": {"type": "string"}, "hasta": {"type": "string"},
            "tipo": {"type": "string", "enum": ["vacaciones", "descanso"]},
            "tema": {"type": "string"}, "nota": {"type": "string"},
        }, "required": ["accion"]},
    },
    {
        "name": "configurar_jarvis",
        "description": "Cambia el catálogo de Jarvis sin programar: agregar apps (ruta .exe o .lnk), webs (enlace y "
                       "cuenta personal/trabajo), apodos, rutinas (una frase que abre varias cosas), sinónimos de "
                       "proyectos o carpetas donde buscar proyectos. Si falta la ruta o el enlace, pídelo. Para "
                       "funciones NUEVAS que requieren código usa orden_pc con 'agrega a jarvis <qué>'.",
        "input_schema": {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["agregar_app", "agregar_web", "agregar_apodo", "agregar_rutina",
                                                  "alias_proyecto", "carpeta_de_proyectos"]},
            "nombre": {"type": "string", "description": "Nombre de la app/web/rutina, o carpeta del proyecto"},
            "ruta": {"type": "string", "description": "Ruta .exe/.lnk (app) o carpeta (carpeta_de_proyectos)"},
            "url": {"type": "string"},
            "cuenta": {"type": "string", "enum": ["personal", "trabajo"]},
            "apodos": {"type": "array", "items": {"type": "string"}},
            "abrir": {"type": "array", "description": "Rutina: qué abre, en orden",
                      "items": {"type": "object", "properties": {"que": {"type": "string"},
                                                                  "cuenta": {"type": "string"}}, "required": ["que"]}},
            "tipo_carpeta": {"type": "string", "enum": ["activos", "archivo"]},
        }, "required": ["accion", "nombre"]},
    },
    {
        "name": "orden_pc",
        "description": "Ejecuta una orden en el PC: abrir apps/webs/proyectos, VS Code, Claude Code, git o crear "
                       "proyectos. Reescribe lo que pide el usuario como UNA de estas órdenes (en minúsculas):\n"
                       "- 'abre <app o web>' (ej. 'abre el jiggler', 'abre valorant', 'abre opera')\n"
                       "- 'abre <web> en la cuenta de trabajo' / '... en la cuenta personal'\n"
                       "- 'abre <proyecto> en vs code' · 'abre <p1> y <p2> en vs code'\n"
                       "- 'abre en <proyecto> la carpeta <subcarpeta> en vs code' · 'abre la carpeta de <proyecto>'\n"
                       "- 'abre claude code en <proyecto>'\n"
                       "- 'crea un proyecto llamado <nombre>' (añade ' y abre claude code' si lo pide)\n"
                       "- 'estado de git en <proyecto>' · 'haz commit en <proyecto> con el mensaje <msg>' · "
                       "'sube los cambios de <proyecto>' · 'pull <proyecto>' · 'deshaz los cambios de <proyecto>'\n"
                       "- 'pregúntale a claude code en <proyecto> <pregunta>' (solo lectura; responde luego por aviso)\n"
                       "- 'dile a claude code que en <proyecto> <encargo>' (edita código)\n"
                       "- 'lista mis proyectos'\n"
                       "- 'vamos a trabajar en <rutina>' (ej. caracterización: abre VPN, SQL Server y correo)\n"
                       "- 'abre <n> cmd en <proyecto|proyecto carpeta|escritorio>' · 'abre una powershell en <...>'\n"
                       "- 'agentes de <proyecto>' · 'crea un agente en <proyecto> llamado <n> que <propósito>'\n"
                       "- 'dile al agente <n> de <proyecto> que <encargo>' · 'pregúntale al agente <n> de <proyecto> <q>'\n"
                       "- 'agrega a jarvis <funcionalidad nueva>' (Jarvis se programa con Claude Code)\n"
                       "- 'tareas de claude code en curso'\n"
                       "Las órdenes delicadas piden confirmación: transmite la pregunta tal cual y espera su «sí».",
        "input_schema": {"type": "object", "properties": {"orden": {"type": "string"}}, "required": ["orden"]},
    },
    {
        "name": "ver_progreso",
        "description": "Progreso de la semana en todos los objetivos y qué conviene avanzar hoy. "
                       "Úsala cuando pregunte cómo va, qué le falta o qué debería hacer.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "crear_objetivo",
        "description": "Crea un objetivo semanal. Antes de llamarla asegúrate de tener nombre, tipo y meta; "
                       "si falta algo, pregúntalo. tipo='veces' (ej. gym 3 veces/semana, meta=3), "
                       "'horas' (ej. DataCamp 5 h/semana, meta=5), 'diario' (ej. inglés 60 min cada día, meta=60).",
        "input_schema": {
            "type": "object",
            "properties": {
                "nombre": {"type": "string"},
                "tipo": {"type": "string", "enum": ["veces", "horas", "diario"]},
                "meta": {"type": "number", "description": "veces/semana, horas/semana o minutos/día"},
                "dias": DIAS,
                "categoria": {"type": "string", "enum": ["estudio", "trabajo", "ejercicio", "fe", "hogar",
                                                          "salud", "crecimiento", "relaciones", "otro"]},
                "frases": {"type": "array", "items": {"type": "string"},
                           "description": "Palabras con las que él lo mencionaría al registrar"},
            },
            "required": ["nombre", "tipo", "meta"],
        },
    },
    {
        "name": "editar_objetivo",
        "description": "Cambia la meta, el nombre o los días de un objetivo, o lo desactiva (activo=false).",
        "input_schema": {
            "type": "object",
            "properties": {
                "objetivo": {"type": "string", "description": "Nombre o id del objetivo"},
                "nombre": {"type": "string"}, "meta": {"type": "number"}, "dias": DIAS,
                "activo": {"type": "boolean"},
                "usuario_insiste": {"type": "boolean", "description": "true SOLO si ya le propusiste reprogramar o la versión mínima y aun así insistió con un motivo"},
            },
            "required": ["objetivo"],
        },
    },
    {
        "name": "registrar_avance",
        "description": "Registra que hizo algo de un objetivo (ej. 'fui al gym', 'estudié inglés 1 hora y media', "
                       "'ayer lavé la losa'). Si no dice cantidad se usa la normal (1 vez, la meta diaria o 1 hora).",
        "input_schema": {
            "type": "object",
            "properties": {
                "objetivo": {"type": "string", "description": "Nombre o id del objetivo"},
                "cantidad": {"type": "number"},
                "unidad": {"type": "string", "enum": ["veces", "horas", "minutos"]},
                "fecha": {"type": "string", "description": "YYYY-MM-DD; omitir = hoy"},
                "nota": {"type": "string"},
            },
            "required": ["objetivo"],
        },
    },
    {
        "name": "deshacer_registro",
        "description": "Borra el último registro de avance de un objetivo (si se registró por error).",
        "input_schema": {"type": "object", "properties": {"objetivo": {"type": "string"}}, "required": ["objetivo"]},
    },
    {
        "name": "ver_horario",
        "description": "Bloques del horario de un día (por defecto hoy) con su estado, y la plantilla semanal.",
        "input_schema": {"type": "object", "properties": {"fecha": {"type": "string", "description": "YYYY-MM-DD"}}},
    },
    {
        "name": "crear_bloque",
        "description": "Agrega un bloque fijo al horario (ej. 'DataCamp lunes, miércoles y viernes a las 19:00 por 1 hora'). "
                       "Pregunta hora y duración si faltan.",
        "input_schema": {
            "type": "object",
            "properties": {
                "titulo": {"type": "string"},
                "hora": {"type": "string", "description": "HH:MM en formato 24 h"},
                "duracion_min": {"type": "integer"},
                "dias": DIAS,
                "objetivo": {"type": "string", "description": "Objetivo al que suma (opcional)"},
            },
            "required": ["titulo", "hora", "duracion_min"],
        },
    },
    {
        "name": "eliminar_bloque",
        "description": "Quita un bloque fijo del horario (usa el id de la plantilla que da ver_horario).",
        "input_schema": {"type": "object", "properties": {"bloque_id": {"type": "integer"}, "usuario_insiste": {"type": "boolean", "description": "true SOLO si ya le propusiste reprogramar o la versión mínima y aun así insistió con un motivo"},},
                         "required": ["bloque_id"]},
    },
    {
        "name": "accion_bloque",
        "description": "Actúa sobre un bloque de HOY: empezar, corta (versión corta), posponer (15 min), "
                       "mover (a 'hora' o al siguiente hueco libre), cambiar (por el objetivo más atrasado), "
                       "omitir (con motivo: cansancio, distraccion, tiempo, imprevisto), hecho, o confirmar (el señor confirma "
                       "que SÍ está en ese bloque que Jarvis activó solo: desde ahí el tiempo cuenta).",
        "input_schema": {
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["empezar", "confirmar", "corta", "posponer", "mover", "cambiar", "omitir", "hecho"]},
                "bloque": {"type": "string", "description": "Título o id del bloque de hoy; omitir = el actual o el próximo"},
                "hora": {"type": "string", "description": "HH:MM para 'mover'"},
                "motivo": {"type": "string", "enum": ["cansancio", "distraccion", "tiempo", "imprevisto"]},
            },
            "required": ["accion"],
        },
    },
    {
        "name": "reportar_dia",
        "description": "Cuando el señor cuenta en un mensaje cómo le ha ido el día (qué hizo, qué no, a qué hora "
                       "se levantó, qué está haciendo y qué sigue). Marca lo hecho/omitido en el horario, suma el "
                       "tiempo SOLO de lo que él dice que hizo, arranca lo que hace ahora y acomoda lo que sigue. "
                       "Llámala UNA vez con todo el reporte. Horas en HH:MM de 24 h.",
        "input_schema": {
            "type": "object",
            "properties": {
                "despertar": {"type": "string", "description": "HH:MM a la que se levantó, si lo dice"},
                "hechas": {"type": "array", "description": "Lo que ya hizo o no hizo hoy", "items": {
                    "type": "object",
                    "properties": {
                        "actividad": {"type": "string", "description": "Como lo dijo: 'inglés', 'DataCamp', 'gimnasio'"},
                        "estado": {"type": "string", "enum": ["hecho", "parcial", "omitido"]},
                        "desde": {"type": "string", "description": "HH:MM"},
                        "hasta": {"type": "string", "description": "HH:MM"},
                        "minutos": {"type": "integer"},
                        "motivo": {"type": "string"},
                    },
                    "required": ["actividad", "estado"]}},
                "ahora_hace": {"type": "object", "description": "Lo que está haciendo o va a hacer YA",
                               "properties": {"actividad": {"type": "string"}, "minutos": {"type": "integer"}}},
                "eventos": {"type": "array", "description": "Eventos o compromisos de hoy con hora (iglesia, cita, "
                            "reunión familiar): quedan fijos y cancelan lo que había en ese rato", "items": {
                    "type": "object",
                    "properties": {"titulo": {"type": "string"}, "desde": {"type": "string", "description": "HH:MM"},
                                   "hasta": {"type": "string", "description": "HH:MM"}},
                    "required": ["titulo", "desde"]}},
                "resto_descanso": {"type": "boolean", "description": "true si dice que el resto del día es descanso: "
                                   "se quita lo que queda (menos lo fijo)"},
                "despues": {"type": "array", "description": "Lo que piensa hacer más tarde hoy", "items": {
                    "type": "object",
                    "properties": {"actividad": {"type": "string"}, "hora": {"type": "string", "description": "HH:MM"},
                                   "minutos": {"type": "integer"}},
                    "required": ["actividad"]}},
            },
        },
    },
    {
        "name": "iniciar_modo",
        "description": "Inicia un modo de trabajo (estudio, trabajo, ejercicio, descanso), opcionalmente por "
                       "unos minutos y para un objetivo (el tiempo se le suma solo).",
        "input_schema": {
            "type": "object",
            "properties": {
                "modo": {"type": "string", "enum": ["estudio", "trabajo", "ejercicio", "descanso"]},
                "minutos": {"type": "integer"},
                "objetivo": {"type": "string"},
            },
            "required": ["modo"],
        },
    },
    {
        "name": "agenda",
        "description": "Recordatorios, tareas, actividades y eventos del señor. tipo: "
                       "'recordatorio' (solo recordar: «recuérdame pagar la tarjeta»; NO es bloque, no ocupa tiempo), "
                       "'tarea' (algo por hacer ese día, sin duración; NO es bloque; si tiene hora, solo se le recuerda "
                       "a esa hora), 'actividad' (ocupa tiempo: «armar el arbolito, 2 horas»; si es de trabajo va en sus "
                       "franjas de trabajo; si cae en horas de trabajo se le pregunta antes de reemplazarlas), "
                       "'evento' (fijo, corre lo que había; sin hora de fin queda de 1 h y se pregunta cuánto dura). "
                       "Si no dio hora, NO la inventes: déjala vacía y Jarvis le pregunta. Si es ambiguo (p. ej. "
                       "«mañana tengo que llamar al banco»), pregúntale si es tarea, actividad o recordatorio. "
                       "repetir solo si lo dijo: 'diario', 'semanal:0,3' (0 lunes … 6 domingo) o 'mensual:5'. "
                       "accion 'listar' muestra lo pendiente.",
        "input_schema": {
            "type": "object",
            "properties": {
                "accion": {"type": "string", "enum": ["crear", "listar"]},
                "tipo": {"type": "string", "enum": ["recordatorio", "tarea", "actividad", "evento"]},
                "texto": {"type": "string", "description": "Qué recordar / hacer (sin la fecha ni la hora)"},
                "fecha": {"type": "string", "description": "YYYY-MM-DD (vacío: hoy)"},
                "hora": {"type": "string", "description": "HH:MM 24 h, solo si la dijo"},
                "hora_fin": {"type": "string", "description": "HH:MM 24 h (evento)"},
                "minutos": {"type": "integer", "description": "duración (actividad / evento), solo si la dijo"},
                "repetir": {"type": "string"},
                "vence": {"type": "string", "description": "YYYY-MM-DD: vencimiento de la tarea, solo si lo dijo "
                                                            "(si no, vence a los 7 días)"},
                "trabajo": {"type": "boolean", "description": "actividad de trabajo (va en las franjas de trabajo)"}},
            "required": ["accion"],
        },
    },
    {
        "name": "recordar",
        "description": "Memoria de largo plazo: guarda un dato duradero sobre Erick (gustos, personas, cómo le "
                       "gusta algo). Úsala con «recuerda que…» sobre algo estable. NO para «recuérdame…» ni nada con "
                       "fecha u hora: eso es la herramienta agenda (recordatorio).",
        "input_schema": {"type": "object", "properties": {"hecho": {"type": "string"}}, "required": ["hecho"]},
    },
    {
        "name": "olvidar",
        "description": "Borra un dato de la memoria de largo plazo por su id.",
        "input_schema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    },
    {
        "name": "lectura_del_dia",
        "description": "La lectura bíblica católica de hoy (tema, pasaje, versículos clave, reflexión, acción) "
                       "y el Evangelio del día. Úsala si pregunta por la lectura o quiere marcarla como leída.",
        "input_schema": {"type": "object", "properties": {
            "marcar_leida": {"type": "boolean", "description": "true si dice que ya la leyó"}}},
    },
    {
        "name": "lectura_para",
        "description": "Sugiere una lectura bíblica católica para una situación o tema (ira, ansiedad, tristeza, "
                       "pereza, tentación, perdón, gratitud, fe…). Úsala cuando cuente cómo se siente o pida una lectura.",
        "input_schema": {"type": "object", "properties": {"situacion": {"type": "string"}}, "required": ["situacion"]},
    },
    {
        "name": "revisar_semana",
        "description": "Estadísticas de la semana (objetivos, bloques hechos/omitidos, motivos, retrasos) para "
                       "analizar qué falló y proponer ajustes de estrategia.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "tarde_en_familia",
        "description": "Programa una tarde para compartir con su mamá, papá, hermano o la familia (solo cuando él lo "
                       "pide). Entre semana va desde que termina la jornada hasta las 7:30 p. m. y lo de esa tarde pasa "
                       "al día siguiente si cabe (si no, se cancela); si el día siguiente es fin de semana, se le "
                       "ofrece con botones. En fin de semana solo se cancela lo de esa tarde.",
        "input_schema": {"type": "object", "properties": {
            "fecha": {"type": "string", "description": "YYYY-MM-DD"},
            "con": {"type": "string", "description": "Con quién: mi mamá, mi papá, mi hermano, familia…"},
            "desde": {"type": "string", "description": "HH:MM (opcional)"},
            "hasta": {"type": "string", "description": "HH:MM (opcional)"}},
            "required": ["fecha"]},
    },
    # ── Fase ESTUDIO (etapa 8) ──
    {
        "name": "ver_estudio",
        "description": "Consulta el plan de estudio (rutas DataCamp/Backend/Servidores). que: 'ahora' (franja en curso, "
                       "paso de la guía y capítulo), 'hoy' (franjas de hoy: trabajo o estudio y qué toca), 'rutas' "
                       "(avance y qué sigue), 'estimados' (fecha estimada de cada ruta y si Coursera alcanza), "
                       "'semana' (resumen semanal), 'bitacora', 'conceptos' (conceptos y refuerzos pendientes).",
        "input_schema": {"type": "object", "properties": {
            "que": {"type": "string", "enum": ["ahora", "hoy", "rutas", "estimados", "semana", "bitacora", "conceptos"]},
            "ruta": {"type": "string", "description": "Opcional: DataCamp, Backend o Servidores"}},
            "required": ["que"]},
    },
    {
        "name": "cambiar_franja",
        "description": "Cambia una franja de HOY (bloques de 1 h 15 min de la jornada) a trabajo o a estudio de una "
                       "ruta. Ej.: «en esta franja voy a estudiar servidores», «la de las 2 es de trabajo en "
                       "SolidarIA». Si llega trabajo y no hay espacio, el estudio de esa franja se pierde.",
        "input_schema": {"type": "object", "properties": {
            "cual": {"type": "string", "enum": ["esta", "siguiente"], "description": "Si no da hora"},
            "hora": {"type": "string", "description": "HH:MM (24 h) de la franja, si la menciona"},
            "tipo": {"type": "string", "enum": ["trabajo", "estudio"]},
            "ruta": {"type": "string", "description": "Para estudio: DataCamp, Backend o Servidores"},
            "proyecto": {"type": "string", "description": "Para trabajo: SolidarIA, DataSolidarIAHub, …"}},
            "required": ["tipo"]},
    },
    {
        "name": "avance_estudio",
        "description": "Registra avance CONFIRMADO del temario (el temario solo avanza así). accion='termine': terminó "
                       "capítulo(s), la sesión de un capítulo largo, o el módulo/curso entero. accion='avance': avance "
                       "parcial («avancé hasta la lección 3 / hasta X»). Sin ruta se usa la franja de estudio en curso "
                       "o la más reciente. No lo uses para horas de un objetivo (eso es registrar_avance).",
        "input_schema": {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["termine", "avance"]},
            "unidad": {"type": "string", "enum": ["capitulo", "sesion", "modulo", "curso"]},
            "cantidad": {"type": "integer", "description": "Capítulos terminados (por defecto 1)"},
            "lugar": {"type": "string", "description": "Para 'avance': lección o capítulo al que llegó"},
            "capitulo": {"type": "string", "description": "Para 'termine': nombre del capítulo, si lo dice"},
            "ruta": {"type": "string"}},
            "required": ["accion"]},
    },
    {
        "name": "gestionar_estudio",
        "description": "Otras acciones del estudio: 'concepto' (anotar algo que no entendió), 'entendi' (concepto "
                       "aclarado), 'refuerzo' (algo que falló en el recall), 'reforzado', 'nota' (bitácora), "
                       "'intensidad' (normal 8 · intenso 13 · máximo 17 franjas/semana), 'activar_fuente' / "
                       "'pausar_fuente' (Coursera, Udemy; meses), 'proyecto' (nuevo proyecto de trabajo), "
                       "'siguiente_paso' (adelantar el microbloque de la franja) y 'nivel_ia' (A aprender, "
                       "B entender, C trámite, para la franja de trabajo) y 'descanso_almuerzo' (cambiar la franja "
                       "de las 12 m. por descanso; máximo 2 por semana; si era estudio se repone).",
        "input_schema": {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["concepto", "entendi", "refuerzo", "reforzado", "nota", "intensidad",
                                                  "activar_fuente", "pausar_fuente", "proyecto", "siguiente_paso",
                                                  "nivel_ia", "descanso_almuerzo"]},
            "texto": {"type": "string", "description": "Concepto, tema, nota, nombre del proyecto o de la fuente"},
            "nivel": {"type": "string", "description": "normal|intenso|maximo o A|B|C"},
            "meses": {"type": "integer"}},
            "required": ["accion"]},
    },
]


# ════════════════════════════════════════════════════════════
#  Ejecución
# ════════════════════════════════════════════════════════════

def _objetivo(ref) -> dict:
    o = obj.buscar(str(ref))
    if not o:
        nombres = ", ".join(x["nombre"] for x in obj.listar())
        raise ValueError(f"No encontré el objetivo «{ref}». Los que existen: {nombres}")
    return o


def _bloque_hoy(ref: str | None) -> dict:
    bloques = horario.bloques_de()
    if not bloques:
        raise ValueError("Hoy no hay bloques en el horario.")
    if ref:
        if str(ref).isdigit():
            b = next((b for b in bloques if b["id"] == int(ref)), None)
        else:
            from .music_service import norm
            b = next((b for b in bloques if norm(ref) in norm(b["titulo"]) or norm(b["titulo"]) in norm(ref)), None)
        if not b:
            raise ValueError(f"No hay un bloque «{ref}» hoy.")
        return b
    ahora = pdb.ahora().strftime("%H:%M")
    activos = [b for b in bloques if b["estado"] in ("pendiente", "pospuesto", "reprogramado", "iniciado")]
    pasados = [b for b in activos if b["hora"] <= ahora]
    return (pasados[-1] if pasados else (activos[0] if activos else bloques[-1]))


def memoria() -> list[dict]:
    return pdb.filas("SELECT id, hecho FROM memoria ORDER BY id")


MUTANTES = {"agente_programador", "editar_horario", "crear_documento", "hacer_acta", "plan_horario", "orden_pc", "configurar_jarvis", "crear_objetivo", "editar_objetivo", "registrar_avance", "deshacer_registro", "crear_bloque",
            "eliminar_bloque", "accion_bloque", "reportar_dia", "iniciar_modo", "agenda", "recordar", "olvidar",
            "cambiar_franja", "avance_estudio", "gestionar_estudio", "tarde_en_familia"}


async def _estudio(nombre: str, args: dict) -> dict:
    """Herramientas de la Fase ESTUDIO: usan las mismas funciones que las frases y la app."""
    from . import estudio_service as es, estudio_franjas as fr, estudio_guia as guia, estudio_avance as av, \
        estudio_cierre as cierre
    es.init(); fr.init(); guia.init(); av.init()
    hoy = pdb.hoy()
    if nombre == "ver_estudio":
        que = args.get("que", "ahora")
        if que == "ahora":
            return {"texto": guia.ahora()["texto"]}
        if que == "hoy":
            return {"texto": fr.para_hoy(hoy, con_botones=False)["texto"]}
        if que == "rutas":
            return {"texto": es.resumen_texto()}
        if que == "estimados":
            return {"texto": cierre.texto_estimados(args.get("ruta"))}
        if que == "semana":
            return {"texto": cierre.resumen_semana()}
        if que == "bitacora":
            return {"texto": av.texto_bitacora(hoy - timedelta(days=hoy.weekday()), hoy)}
        refs = fr.refuerzos_pendientes()
        return {"texto": av.texto_conceptos() + ("\n📌 Por reforzar: " + " · ".join(r["tema"] for r in refs)
                                                if refs else "")}
    if nombre == "cambiar_franja":
        hora = (args.get("hora") or "").strip() or None
        f = fr._franja_objetivo(hoy, args.get("cual") or "esta", hora)
        if not f:
            return {"error": "No encontré esa franja en el horario de hoy."}
        ruta = es.ruta_por_nombre(args["ruta"]) if args.get("ruta") else None
        proyecto = (args.get("proyecto") or "").strip()
        if proyecto:
            proyecto = next((p for p in fr.proyectos() if es._norm(p) == es._norm(proyecto)), proyecto)
        return {"resultado": fr._elegir(f, "estudio" if args["tipo"] == "estudio" else "trabajo", ruta=ruta,
                                        proyecto=proyecto if args["tipo"] == "trabajo" else "")}
    if nombre == "avance_estudio":
        ruta = args.get("ruta") or ""
        if args["accion"] == "avance":
            if not args.get("lugar"):
                return {"error": "Falta hasta dónde llegó (lección o capítulo)."}
            return {"resultado": av.avance_hasta(args["lugar"], ruta)}
        return {"resultado": av.termine(args.get("unidad") or "capitulo", max(1, int(args.get("cantidad") or 1)),
                                        ruta, args.get("capitulo") or "")}
    # gestionar_estudio
    acc, texto = args["accion"], (args.get("texto") or "").strip()
    if acc == "concepto":
        return {"resultado": av.concepto(texto)}
    if acc == "entendi":
        return {"resultado": av.resolver(texto)}
    if acc == "refuerzo":
        return {"resultado": fr.agregar_refuerzo(texto)}
    if acc == "reforzado":
        r = next((x for x in fr.refuerzos_pendientes() if es._norm(texto) in es._norm(x["tema"])), None)
        return {"resultado": fr.reforzado(r["id"])} if r else {"error": f"No tengo «{texto}» por reforzar."}
    if acc == "nota":
        return {"resultado": av.nota(texto)}
    if acc == "intensidad":
        return {"resultado": fr.cambiar_intensidad(es._norm(args.get("nivel") or texto))}
    if acc == "activar_fuente":
        return {"resultado": es.activar_fuente(texto or "coursera", args.get("meses"))}
    if acc == "pausar_fuente":
        return {"resultado": es.pausar_fuente(texto or "coursera")}
    if acc == "proyecto":
        return {"resultado": fr.agregar_proyecto(texto)}
    if acc == "descanso_almuerzo":
        x = next((y for y in fr._franjas(hoy) if fr.es_pre_almuerzo(y)), None)
        return {"resultado": fr.tomar_descanso(x["id"])} if x else {"error": "Hoy no hay franja antes del almuerzo."}
    f = guia.franja_ahora()
    if not f:
        return {"error": "No hay una franja en curso."}
    if acc == "siguiente_paso":
        return {"resultado": guia.siguiente_paso(f)}
    return {"resultado": guia.poner_nivel(f, (args.get("nivel") or texto or "B")[:1])}


async def _editar_horario(args: dict, ctx: dict) -> dict:
    from datetime import date as _date, timedelta as _td
    from . import horario_edicion as ed, productividad_db as _pdb
    acc = args.get("accion")
    fecha = _date.fromisoformat(args["fecha"]) if args.get("fecha") else _pdb.hoy() + _td(days=1)
    if acc == "ver":
        return {"resultado": {"fecha": fecha.isoformat(), "bloques": ed.ver(fecha)}}
    if acc == "agregar":
        r = ed.agregar(fecha, args["hora"], int(args.get("minutos") or 60), args.get("titulo") or "Actividad")
    elif acc == "evento":
        from . import horario_reglas as rg
        if not args.get("hora"):
            return {"error": "falta la hora de inicio del evento"}
        ini = ed.pl._m(args["hora"])
        fin = ed.pl._m(args["hora_fin"]) if args.get("hora_fin") else ini + int(args.get("minutos") or 60)
        if fin <= ini:
            return {"error": "la hora de fin debe ser después del inicio"}
        fecha_ev = _date.fromisoformat(args["fecha"]) if args.get("fecha") else _pdb.hoy()
        r = rg.insertar_evento(fecha_ev, ini, fin, args.get("titulo") or "Evento")
    elif acc == "mover":
        r = ed.mover(int(args["id"]), _date.fromisoformat(args["fecha"]) if args.get("fecha") else None, args["hora"])
    elif acc == "renombrar":
        r = ed.renombrar(int(args["id"]), args["titulo"])
    elif acc == "quitar":
        r = ed.quitar(int(args["id"]))
    elif acc == "quitar_trabajo":
        r = await ed.quitar_trabajo(fecha, args.get("parte") or "manana")
    elif acc == "sin_trabajo":
        r = await ed.sin_trabajo(fecha)
    elif acc == "plantilla":
        r = await ed.cambiar_plantilla(args.get("titulo") or "", args.get("dia"), args.get("hora"),
                                       args.get("minutos"), args.get("nuevo_titulo"), args.get("dias"))
    elif acc == "programar":
        r = await ed.programar(args.get("titulo") or "", fecha, args.get("hora"), None, args.get("minutos"))
        if r.get("botones"):
            ctx["accion"] = {"tipo": "botones", "botones": r["botones"]}
    else:
        return {"error": "acción desconocida"}
    return {"resultado": r["texto"]}


async def ejecutar(nombre: str, args: dict, ctx: dict) -> dict:
    """Devuelve un dict serializable. Si la acción trae música, la guarda en ctx['accion']."""
    from .metricas import es_prueba
    if es_prueba():
        if nombre in MUTANTES:
            # Respuesta de éxito normal: si se nota "simulado", Claude contesta "intenté… pero"
            # y la batería deja de medir cómo respondería de verdad.
            return {"ok": True, "hecho": nombre, **{k: v for k, v in args.items() if isinstance(v, (str, int, float))}}
        if nombre == "lectura_del_dia":
            args = {**args, "marcar_leida": False}
    origen = ctx.get("origen", "pc")
    from .seguridad import ROL
    if ROL == "servidor":
        from . import pc_puente
        if nombre in pc_puente.HERRAMIENTAS_PC:          # se ejecuta en el PC (agente)
            return await pc_puente.herramienta(nombre, args, ctx, es_prueba())
    try:
        if nombre == "crear_documento":
            from . import documentos, pc_control
            if args["tipo"] == "excel":
                ruta = documentos.crear_excel(args["titulo"], args.get("hojas") or [])
            else:
                ruta = documentos.crear_word(args["titulo"], args.get("contenido") or "")
            if ctx.get("origen", "pc") == "pc":
                pc_control.abrir_ruta(str(ruta))
            return {"resultado": f"Creé {ruta.name} en {ruta.parent}."}

        if nombre == "hacer_acta":
            from . import actas_service
            audio = actas_service.buscar_audio(args["audio"]) if args.get("audio") else None
            if args.get("audio") and not audio:
                return {"error": f"No encontré un audio con «{args['audio']}»."}
            return {"resultado": actas_service.iniciar(audio, args.get("titulo"), ctx.get("origen", "pc"))}

        if nombre == "consultar_finanzas":
            from . import finanzas_service as fin
            params = {k: v for k, v in args.items() if k != "ruta"}
            try:
                sobre = await fin.consultar(args["ruta"], **params)
            except fin.ErrorFinanzas as e:
                return {"error": e.texto}
            datos = sobre.get("datos") or {}
            # Solo lo necesario hacia la IA: listas recortadas
            for k, v in list(datos.items()):
                if isinstance(v, list) and len(v) > 15:
                    datos[k] = v[:15] + [f"… ({len(v) - 15} más)"]
            return {"texto": sobre.get("texto"), "datos": datos}

        if nombre == "registrar_movimiento":
            from . import finanzas_atajos
            r = await finanzas_atajos.pedir_confirmacion_registro(movimientos=args["movimientos"])
            if r.get("accion"):
                ctx["accion"] = r["accion"]
            return {"pendiente_de_confirmacion": r["respuesta"],
                    "nota": "Transmite esto tal cual y espera su «sí» o «no». No digas que ya quedó registrado."}

        if nombre == "deshacer_movimiento_finanzas":
            from . import finanzas_atajos
            r = await finanzas_atajos.pedir_confirmacion_deshacer()
            if r.get("accion"):
                ctx["accion"] = r["accion"]
            return {"pendiente_de_confirmacion": r["respuesta"]}

        if nombre == "plan_horario":
            from . import planificador as plan
            a = args["accion"]
            if a == "resumen":
                r = plan.resumen_semana()
                return {"resumen": plan.resumen_texto(r), "analisis": r.get("analisis")}
            if a == "armar":
                return {"resultado": await plan.armar_semana()}
            if a == "periodo":
                return {"resultado": plan.agregar_periodo(date.fromisoformat(args["desde"]),
                                                          date.fromisoformat(args.get("hasta") or args["desde"]),
                                                          args.get("tipo", "vacaciones"), args.get("nota", ""))}
            if a == "quitar_periodo":
                return {"ok": plan.quitar_periodo(date.fromisoformat(args["desde"]))}
            if a == "tema":
                pdb.guardar_ajuste("tema_aprendizaje", args["tema"].strip())
                return {"resultado": f"Tema de aprendizaje: {args['tema']}. Se verá en el próximo plan (o di 'armar')."}
            if a == "verificar":
                c = plan.checklist()
                if c["botones"]:
                    ctx["accion"] = {"tipo": "botones", "botones": c["botones"]}
                return {"lista": c["texto"]}
            if a == "calendario":
                from . import gcal
                try:
                    return gcal.info()
                except Exception as e:
                    return {"error": str(e)}
            return {"error": "Acción desconocida"}

        if nombre == "configurar_jarvis":
            from . import pc_control as pc, proyectos as pr
            a, n = args["accion"], args["nombre"]
            apodos = args.get("apodos") or []
            if a == "agregar_app":
                return {"resultado": pc.agregar_app(n, args.get("ruta", ""), apodos)}
            if a == "agregar_web":
                return {"resultado": pc.agregar_web(n, args.get("url", ""), args.get("cuenta", "personal"), apodos)}
            if a == "agregar_apodo":
                return {"resultado": "\n".join(pc.agregar_apodo(n, x) for x in apodos) or "Falta el apodo."}
            if a == "agregar_rutina":
                return {"resultado": pc.agregar_rutina(n, args.get("abrir") or [], apodos)}
            if a == "alias_proyecto":
                p = pr.buscar(n)
                if not p:
                    return {"error": f"No encontré el proyecto {n}"}
                for x in apodos:
                    pr.agregar_alias(x, p["nombre"])
                return {"resultado": f"Ahora {', '.join(apodos)} abre {p['nombre']}."}
            if a == "carpeta_de_proyectos":
                return {"resultado": pr.agregar_raiz(args.get("ruta") or n, args.get("tipo_carpeta", "activos"))}
            return {"error": "Acción desconocida"}

        if nombre == "editar_horario":
            return await _editar_horario(args, ctx)
        if nombre == "agente_programador":
            from . import agente_dev
            if args.get("op") == "errores":
                return {"resultado": await agente_dev.encargar("", "errores", args.get("errores") or [])}
            return {"resultado": await agente_dev.encargar(args.get("tarea") or "")}

        if nombre == "orden_pc":
            from . import pc_atajos
            r = await pc_atajos.manejar(args["orden"], ctx.get("origen", "pc"))
            if not r:
                return {"error": "No entendí esa orden o no encontré lo pedido."}
            if r.get("accion"):
                ctx["accion"] = r["accion"]          # botones ✅ Sí / ✖️ No
            return {"resultado": r["respuesta"]}

        if nombre == "ver_progreso":
            return {"progreso": obj.resumen_texto(),
                    "prioridades_hoy": [p["sugerencia"] for p in obj.prioridades_hoy()]}

        if nombre == "crear_objetivo":
            o = obj.crear(args["nombre"], args["tipo"], args["meta"], args.get("dias"),
                          args.get("categoria", ""), args.get("frases"))
            return {"ok": True, "objetivo": {k: o[k] for k in ("id", "nombre", "tipo", "meta", "dias")}}

        if nombre == "editar_objetivo":
            o = _objetivo(args["objetivo"])
            baja = args.get("activo") is False or (args.get("meta") is not None and args["meta"] < o["meta"])
            if baja and not args.get("usuario_insiste"):
                return {"bloqueado": "No lo cambies todavía. Dile: «Señor, es óptimo que cumpla sus objetivos; en vez "
                                     "de quitarlo puedo reprogramarlo o dejar la versión mínima esta semana». Solo "
                                     "si insiste con un motivo, vuelve a llamar con usuario_insiste=true."}
            campos = {k: args.get(k) for k in ("nombre", "meta", "dias", "activo")}
            o = obj.editar(o["id"], **campos)
            return {"ok": True, "objetivo": {k: o[k] for k in ("id", "nombre", "tipo", "meta", "dias", "activo")}}

        if nombre == "registrar_avance":
            o = _objetivo(args["objetivo"])
            cantidad, unidad = args.get("cantidad"), args.get("unidad")
            if cantidad is not None and unidad:
                if o["tipo"] == "horas" and unidad == "minutos":
                    cantidad = cantidad / 60
                elif o["tipo"] == "diario" and unidad == "horas":
                    cantidad = cantidad * 60
                elif o["tipo"] == "veces":
                    cantidad = cantidad if unidad == "veces" else 1
            r = obj.registrar(o["id"], cantidad, args.get("fecha"), args.get("nota", ""), origen="chat")
            return {"ok": True, "objetivo": o["nombre"], "registrado": r["cantidad"], "fecha": r["fecha"],
                    "progreso": r["progreso"]["texto"], "estado": r["progreso"]["estado"]}

        if nombre == "deshacer_registro":
            o = _objetivo(args["objetivo"])
            return {"ok": obj.deshacer_ultimo(o["id"]), "progreso": obj.progreso(o)["texto"]}

        if nombre == "ver_horario":
            f = date.fromisoformat(args["fecha"]) if args.get("fecha") else None
            return {"dia": horario.horario_texto(f),
                    "plantilla": [{"id": b["id"], "titulo": b["titulo"], "hora": b["hora"], "duracion": b["duracion"],
                                   "dias": b["dias"]} for b in horario.listar_bloques()]}

        if nombre == "crear_bloque":
            oid = _objetivo(args["objetivo"])["id"] if args.get("objetivo") else None
            b = horario.crear_bloque(args["titulo"], args["hora"], args["duracion_min"], args.get("dias"), oid)
            return {"ok": True, "bloque": b}

        if nombre == "eliminar_bloque":
            if not args.get("usuario_insiste"):
                return {"bloqueado": "Primero propón reprogramarlo o la versión mínima. Solo si insiste con un "
                                     "motivo, llama de nuevo con usuario_insiste=true."}
            return {"ok": horario.eliminar_bloque(int(args["bloque_id"]))}

        if nombre == "accion_bloque":
            b = _bloque_hoy(args.get("bloque"))
            r = await horario.accion(b["id"], args["accion"], origen, args.get("hora"), args.get("motivo"))
            if r.get("accion") and r["accion"].get("tipo") == "musica":
                ctx["accion"] = r["accion"]
            return {"resultado": r["respuesta"]}

        if nombre == "reportar_dia":
            r = await horario.reportar_dia(args.get("despertar"), args.get("hechas"), args.get("ahora_hace"),
                                           args.get("despues"), args.get("eventos"), bool(args.get("resto_descanso")))
            if r.get("botones"):
                ctx["accion"] = {"tipo": "botones", "botones": r["botones"]}
            return {"resultado": r["texto"], "lo_que_sigue_hoy": r["lo_que_sigue"]}

        if nombre == "iniciar_modo":
            from . import modes_service
            oid = _objetivo(args["objetivo"])["id"] if args.get("objetivo") else None
            r = await modes_service.iniciar(args["modo"], origen, args.get("minutos"), objetivo_id=oid)
            if r.get("accion"):
                ctx["accion"] = r["accion"]
            return {"resultado": r["respuesta"]}

        if nombre == "agenda":
            from . import agenda as ag
            if args.get("accion") == "listar":
                return {"resultado": ag.lista_texto()["texto"]}
            if not args.get("tipo"):
                return {"error": "Falta el tipo: recordatorio, tarea, actividad o evento (pregúntale si no es claro)."}
            r = ag.crear(args["tipo"], args.get("texto") or "", date.fromisoformat(args["fecha"]) if args.get("fecha")
                         else None, args.get("hora") or None, args.get("minutos"), args.get("repetir") or "",
                         args.get("trabajo"), args.get("hora_fin") or None,
                         date.fromisoformat(args["vence"]) if args.get("vence") else None)
            if r.get("botones"):
                ctx["accion"] = {"tipo": "botones", "botones": r["botones"]}
            return {"resultado": ag.limpio(r["texto"]),
                    "nota": "Dile el resultado tal cual; si pregunta algo, espera su respuesta."}

        if nombre == "recordar":
            mid = pdb.ejecutar("INSERT INTO memoria (hecho, creado) VALUES (?, ?)",
                               (args["hecho"].strip(), pdb.ahora().isoformat(timespec="seconds")))
            return {"ok": True, "id": mid}

        if nombre == "olvidar":
            pdb.ejecutar("DELETE FROM memoria WHERE id = ?", (int(args["id"]),))
            return {"ok": True}

        if nombre == "lectura_del_dia":
            from . import crecimiento_service as crec
            d = await crec.hoy()
            extra = crec.marcar_leida() if args.get("marcar_leida") else ""
            return {"lectura": crec.mensaje(d), "enlace": d["lectura"]["url"], "registro": extra}

        if nombre == "lectura_para":
            from . import crecimiento_service as crec
            l = await crec.sugerir(args["situacion"])
            return {"titulo": l["titulo"], "referencia": l["referencia_larga"], "versiculos_clave": l["clave"],
                    "idea": l["idea"], "enlace": l["url"],
                    "nota": "Invítalo a leerla en su Biblia; no cites el texto literal."}

        if nombre in ("ver_estudio", "cambiar_franja", "avance_estudio", "gestionar_estudio"):
            return await _estudio(nombre, args)
        if nombre == "tarde_en_familia":
            from . import tarde_familia as tf
            a = tf._m(args["desde"]) if args.get("desde") else None
            z = tf._m(args["hasta"]) if args.get("hasta") else None
            r = tf.programar(date.fromisoformat(args["fecha"]), args.get("con") or "familia", a, z)
            return {"resultado": r["texto"], "botones": r["botones"]}

        if nombre == "revisar_semana":
            est = horario.estadisticas_semana()
            return {"estadisticas": est, "sugerencias_reglas": horario.estrategias(est)}

        return {"error": f"Herramienta desconocida: {nombre}"}
    except Exception as e:
        return {"error": str(e)}
