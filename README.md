# 🤖 JARVIS — Asistente Personal con IA

Asistente de escritorio para Windows activado por voz y aplausos. Integra Google Calendar, abre tu entorno de desarrollo y responde comandos en español con voz neural.

---

## ✨ Funcionalidades

- **Activación por doble aplauso** — sin tocar el teclado
- **Wake word "Jarvis"** — di su nombre para activarlo
- **Saludos inteligentes** — detecta si es mañana, tarde o noche
- **Consulta de calendario** — eventos de hoy, mañana o fecha específica
- **Agendado por voz** — con confirmación paso a paso
- **Esfera visual animada** — pulsa en tiempo real cuando Jarvis habla
- **Voz neural en español** — sin API key, usando Microsoft Edge TTS
- **Abre tu entorno de trabajo** — VS Code + terminales + YouTube

---

## 📁 Estructura del proyecto

```
jarvis-windows/
├── jarvis.py               ← punto de entrada
├── requirements.txt        ← dependencias pip
├── .gitignore
│
├── config/
│   ├── settings.json       ← configuración del usuario ⭐
│   └── voz.json            ← configuración de la voz
│
├── credentials/            ← NUNCA se sube a git
│   ├── google_credentials.json
│   ├── google_token.json
│   └── .env
│
├── modules/
│   ├── config.py           ← carga settings.json
│   ├── listener.py         ← detección de aplausos
│   ├── voice.py            ← síntesis de voz (edge-tts + pygame)
│   ├── speech_listener.py  ← reconocimiento de voz + comandos
│   ├── calendar_manager.py ← integración Google Calendar
│   └── date_parser.py      ← parseo de fechas en español
│
└── ui/
    ├── sphere.html         ← esfera visual (se abre en el navegador)
    └── ws_server.py        ← servidor WebSocket local
```

---

## ⚙️ Instalación

### 1. Requisitos

- Windows 10/11
- Python 3.10 o superior
- Conexión a internet (para voz y Google Calendar)
- Micrófono

### 2. Instalar dependencias

```bash
pip install sounddevice numpy edge-tts pygame pyttsx3 websockets SpeechRecognition pyaudio google-auth-oauthlib google-auth-httplib2 google-api-python-client tzlocal
```

> ⚠️ Si `pyaudio` falla en Windows:
>
> ```bash
> pip install pipwin
> pipwin install pyaudio
> ```

### 3. Configurar el usuario

Edita `config/settings.json`:

```json
{
  "usuario": {
    "nombre": "Erick",
    "tratamiento": "señor"
  },
  "youtube_url": "https://www.youtube.com/watch?v=hEIexwwiKKU",
  "nuevo_proyecto": "C:/Users/TU_USUARIO/Desktop/mi_proyecto",
  "threshold": 0.15,
  "cooldown": 0.1,
  "double_window": 2.0
}
```

| Campo            | Descripción                              | Ejemplo                             |
| ---------------- | ---------------------------------------- | ----------------------------------- |
| `nombre`         | Tu nombre                                | `"María"`                           |
| `tratamiento`    | Cómo te llama Jarvis                     | `"señor"` / `"señora"` / `"doctor"` |
| `youtube_url`    | URL que abre al llegar a casa            | cualquier URL de YouTube            |
| `nuevo_proyecto` | Carpeta que abre en VS Code              | ruta completa en Windows            |
| `threshold`      | Sensibilidad del micrófono para aplausos | `0.10`–`0.25`                       |
| `double_window`  | Segundos entre los dos aplausos          | `1.5`–`3.0`                         |

### 4. Configurar la voz

Edita `config/voz.json`:

```json
{
  "voice": "es-ES-AlvaroNeural",
  "rate": "+0%",
  "volume": "+0%"
}
```

**Voces disponibles en español (gratuitas, sin API key):**

| Voz                  | Género    | Acento    |
| -------------------- | --------- | --------- |
| `es-ES-AlvaroNeural` | Masculino | España    |
| `es-CO-SalomeNeural` | Femenino  | Colombia  |
| `es-MX-JorgeNeural`  | Masculino | México    |
| `es-MX-DaliaNeural`  | Femenino  | México    |
| `es-AR-TomasNeural`  | Masculino | Argentina |

Ajusta `rate` para la velocidad: `"+10%"` más rápido, `"-10%"` más lento.

### 5. Configurar Google Calendar

1. Ve a [console.cloud.google.com](https://console.cloud.google.com)
2. Crea un proyecto nuevo (ej: `jarvis-personal`)
3. Activa la **Google Calendar API**
4. Ve a **Credenciales** → **Crear credenciales** → **ID de cliente OAuth 2.0**
5. Tipo de aplicación: **Aplicación de escritorio**
6. Descarga el archivo JSON y guárdalo como:
   ```
   credentials/google_credentials.json
   ```
7. Ve a **Pantalla de consentimiento OAuth** → **Usuarios de prueba** → agrega tu correo Gmail
8. La primera vez que uses el calendario, se abrirá el navegador para autorizar. Después el token se guarda automáticamente en `credentials/google_token.json`

### 6. Configurar las terminales (opcional)

Crea o edita `terminales.bat` en la raíz del proyecto con los comandos que quieras ejecutar al llegar a casa:

```bat
@echo off
start cmd /k "cd /d C:\tu_proyecto && npm start"
start cmd /k "cd /d C:\tu_proyecto && python servidor.py"
start cmd /k "cd /d C:\"
```

Jarvis abre las 3 terminales y las organiza automáticamente:

```
┌─────────────────┬─────────────────┐
│                 │   Terminal 2    │
│   Terminal 1    ├─────────────────┤
│   (izquierda)   │   Terminal 3    │
└─────────────────┴─────────────────┘
```

---

## 🚀 Uso

```bash
python jarvis.py
```

Al arrancar:

1. Se abre la esfera visual en el navegador
2. El punto verde indica que el WebSocket está conectado
3. Jarvis calibra el micrófono (2 segundos)
4. Listo para escuchar

---

## 🎤 Comandos de voz

### Activación

| Lo que dices             | Resultado                                               |
| ------------------------ | ------------------------------------------------------- |
| `"Jarvis"`               | Jarvis pregunta en qué puede ayudar y espera tu comando |
| `"Jarvis buenos días"`   | Saludo de mañana + pregunta                             |
| `"Jarvis buenas tardes"` | Saludo de tarde + pregunta                              |
| `"Jarvis buenas noches"` | Saludo de noche + pregunta                              |
| `"Jarvis ¿cómo estás?"`  | Responde sobre su estado                                |

### Calendario

| Lo que dices                         | Resultado                 |
| ------------------------------------ | ------------------------- |
| `"Jarvis ¿qué tengo hoy?"`           | Lee tus eventos de hoy    |
| `"Jarvis ¿qué tengo mañana?"`        | Lee tus eventos de mañana |
| `"Jarvis ¿qué tengo el 25 de mayo?"` | Lee eventos de esa fecha  |
| `"Jarvis agenda una tarea"`          | Inicia flujo de agendado  |

Si no hay eventos, Jarvis pregunta si deseas agendar algo para ese día.

### Flujo de agendado

```
Tú:     "Jarvis, agenda una tarea"
Jarvis: "¿Para qué fecha?"

Tú:     "veinticinco de mayo"
Jarvis: "La fecha es 25 de mayo de 2026. ¿Sí o no?"

Tú:     "sí"
Jarvis: "¿A qué hora?"

Tú:     "tres de la tarde"
Jarvis: "La hora es 3:00 PM. ¿Sí o no?"
...
```

En cualquier paso puedes decir **"cancelar"** para abortar, o **"no"** para repetir esa pregunta.

**Fechas reconocidas:** hoy, mañana, pasado mañana, o cualquier combinación de día + mes en español (ej: "quince de junio", "3 de agosto"). El año por defecto es 2026.

**Horas reconocidas:** "tres de la tarde", "diez de la mañana", "nueve y media", "15:30", "sin hora" (evento de todo el día).

### Control

| Lo que dices                   | Resultado                 |
| ------------------------------ | ------------------------- |
| `"Jarvis para"` / `"silencio"` | Detiene la escucha activa |
| `"Jarvis gracias"`             | Responde amablemente      |
| `"Jarvis música"`              | Abre YouTube              |
| `"Jarvis proyecto"`            | Abre VS Code              |

### Doble aplauso

Dos aplausos en menos de 2 segundos activan la **secuencia de bienvenida**:

1. Jarvis saluda con voz
2. Abre YouTube con tu música
3. Abre VS Code en tu proyecto
4. Ejecuta `terminales.bat` y organiza las ventanas

---

## 🎨 Esfera visual

La esfera cambia de color según el estado de Jarvis:

| Color               | Estado                 |
| ------------------- | ---------------------- |
| 🟣 Morado           | En espera              |
| 🟠 Fucsia / naranja | Hablando               |
| 🟢 Verde            | Escuchando activamente |

El punto en la esquina superior derecha indica la conexión WebSocket:

- 🟢 Verde → conectado
- ⚫ Gris → desconectado (recarga la página)

---

## 🔧 Ajuste del micrófono

Si Jarvis no detecta los aplausos correctamente, ajusta `threshold` en `settings.json`:

| Situación               | Valor sugerido               |
| ----------------------- | ---------------------------- |
| No detecta aplausos     | Bajar a `0.10`               |
| Detecta ruido ambiental | Subir a `0.25`               |
| Detecta su propia voz   | Ya corregido automáticamente |

Si la voz de Jarvis se escucha a sí misma como comando, sube el delay en `modules/voice.py` línea con `_t.sleep(1.4)` a `2.0`.

---

## 🔑 API Keys necesarias

| Servicio            | Necesaria | Costo             | Dónde obtenerla       |
| ------------------- | --------- | ----------------- | --------------------- |
| Voz (edge-tts)      | ❌ No     | Gratis            | —                     |
| Google Calendar     | ✅ Sí     | Gratis            | Google Cloud Console  |
| Claude API (Fase 4) | ✅ Sí     | $5 crédito gratis | console.anthropic.com |

---

## 📝 Notas

- `credentials/` nunca se sube a git — contiene tus claves privadas
- `terminales.bat` tampoco se sube — es específico de tu máquina
- El token de Google se renueva automáticamente, no necesitas re-autorizar
- Jarvis funciona sin Google Calendar (las fases 1–1.5 son completamente locales)
