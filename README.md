# padito 🎛

**Convertí ese iPad viejo que junta polvo en un panel de control para tu Mac.** Gratis, sin cuentas, sin nube y sin instalar nada en el iPad.

*Turn your old iPad into a free, local macropad and widget dashboard for your Mac — no app, no account, no cloud.*

<p align="center">
  <img src="docs/principal.jpg" width="720" alt="padito en un iPad: reloj, relojes mundiales, próxima reunión, música y botones">
</p>

padito es un servidor chiquito en Python (solo librería estándar) que corre en tu Mac y sirve una página web que el iPad abre en Safari. Funciona en iPads con iOS 9.3 o más nuevos.

## Qué hace

- 🎛 **Botones estilo Centro de Control:** música, volumen, micrófono, capturas, atajos de teclado, apps, links, Atajos de macOS, AppleScript o cualquier comando.
- 🕐 **Reloj** grande y **relojes mundiales** analógicos, con el clima al lado de la fecha.
- 📅 **Google Calendar:** la próxima reunión con cuenta regresiva y un botón **Unirme** que abre el Meet, Zoom o Teams en la Mac.
- ✳️ **Claude rápido:** dictás una pregunta en el iPad y te responde usando Claude Code de tu Mac. Incluye atajos que trabajan sobre lo que copiaste.
- 📋 **Portapapeles compartido:** texto en las dos direcciones, y fotos del iPad a la Mac.
- 🪟 **Ventanas** con [Rectangle](https://rectangleapp.com): mitades, tercios, maximizar, mover a otro monitor.
- 📱 **Tus apps** con sus íconos reales, como en la pantalla de inicio.
- 🎵 **Lo que está sonando** en Spotify o Apple Music (app o web), con slider de volumen.
- ⏱ **Pomodoro** con aro de progreso.
- 🌙 Diseño estilo iPadOS en modo oscuro, o un tema claro estilo Google.

| Agenda | Claude | Ventanas | Emparejamiento |
|---|---|---|---|
| ![Agenda](docs/agenda.jpg) | ![Claude](docs/claude.jpg) | ![Ventanas](docs/ventanas.jpg) | ![PIN](docs/pin.jpg) |

## Requisitos

- Una Mac con macOS y Python 3.9 o más nuevo (viene con las Command Line Tools de Xcode).
- Un iPad (o cualquier tablet o teléfono con navegador) en la misma red Wi-Fi.
- Opcional: [Claude Code](https://docs.claude.com/en/docs/claude-code) para "Claude rápido" y [Rectangle](https://rectangleapp.com) para las ventanas.

## Instalación (2 minutos)

```bash
git clone https://github.com/guzzipa/padito.git
cd padito
python3 server.py
```

1. La terminal muestra una URL (`http://192.168.x.x:8765`) y un **PIN de 6 dígitos**.
2. En el iPad abrí esa URL en Safari e ingresá el PIN. Queda emparejado.
3. Compartir → **Agregar a pantalla de inicio**, para usarlo a pantalla completa como una app (pide el PIN una vez más).
4. En el iPad: Ajustes → Pantalla y brillo → **Bloqueo automático: Nunca**.

La Terminal tiene que quedar abierta mientras lo usás (podés minimizarla). Para arrancarlo con doble clic, usá `iniciar.command`.

## Permisos de la Mac (primera vez)

macOS va a pedir permisos la primera vez que uses cada tipo de botón. Hay que dárselos a la **Terminal**:

- **Atajos de teclado** (Spotlight, Mission Control, mic de Meet/Zoom, bloquear): Ajustes del Sistema → Privacidad y seguridad → **Accesibilidad** → activar Terminal.
- **Spotify / Music**: aparece un cartel de "Automatización". Tocá Permitir.
- **Captura de pantalla**: Privacidad y seguridad → **Grabación de pantalla** → Terminal.

## Personalizar: `config.json`

Al arrancar por primera vez se crea `config.json` a partir de `config.example.json`. Ese archivo es tuyo: no se sube a git (está en `.gitignore`), así que podés poner tu calendario y tu mail tranquilo.

Cada botón tiene `label`, `symbol` o `icon`, `color` opcional y una `action`. Los cambios se ven al recargar la página en el iPad, sin reiniciar el servidor.

| type | ejemplo | qué hace |
|---|---|---|
| `media` | `{"type":"media","op":"playpause"}` (`next`, `previous`) | Controla Spotify o Music |
| `volume` | `{"type":"volume","op":"up"}` (`down`, `mute`) | Volumen del sistema |
| `mic` | `{"type":"mic"}` | Mutea / desmutea el micrófono del sistema |
| `app` | `{"type":"app","name":"Slack"}` | Abre o trae al frente una app. Muestra su ícono real solo. Con `"fallback_url"` abre la web si la app no está instalada |
| `url` | `{"type":"url","url":"https://..."}` | Abre un link. Con `"background": true` no le saca el foco a la ventana actual (ideal para Rectangle) |
| `keys` | `{"type":"keys","key":"d","modifiers":["cmd"]}` | Atajo de teclado (`cmd`, `shift`, `alt`, `ctrl`). Para teclas especiales usá `"key_code": 126` |
| `shortcut` | `{"type":"shortcut","name":"Mi atajo"}` | Corre un atajo de la app **Atajos** (acá está lo más potente: luces, Home Assistant, focos, etc.) |
| `screenshot` | `{"type":"screenshot","mode":"selection"}` (`clipboard`, `file`) | Captura de pantalla |
| `sleep_display` | `{"type":"sleep_display"}` | Apaga la pantalla de la Mac |
| `applescript` | `{"type":"applescript","script":"..."}` | Cualquier AppleScript |
| `shell` | `{"type":"shell","command":"..."}` | Cualquier comando de terminal |

**Estilo pantalla de inicio:** con `"layout": "springboard"` en una página, los botones se ven como íconos de apps de iPad, sin tarjetas. La página automática de apps ya viene así.

**Página automática de apps:** una página con `"auto_apps": true` lista todas las apps de tu Mac con sus íconos reales, primero las que usaste hace menos (se actualiza cada 10 min). Usá `"columns"` para cambiar la cantidad por fila y `"limit"` para mostrar solo las N primeras.

**Pestañas:** cada página puede llevar `"symbol"` para elegir el ícono de su pestaña (si no, se elige uno según el tipo o el nombre).

**Páginas especiales:** `"type": "agenda"`, `"type": "claude"` y `"type": "clipboard"` muestran esas pantallas en lugar de botones.

**Confirmación:** para botones delicados (abrir una puerta, apagar algo), agregá `"confirm": "¿Abrir la puerta?"` y opcionalmente `"confirm_ok": "Abrir"`. Antes de ejecutar aparece una alerta estilo iOS.

**Interruptores:** con `"toggle"` (`playing`, `muted`, `mic_off`, `display_asleep`, `locked`, `dnd`, `meet_mic_off`, `meet_cam_off`, `zoom_mic_off`, `zoom_cam_off`) el botón muestra el estado real en vez del tilde verde, y con `"on": {"label", "symbol", "color"}` definís cómo se ve cuando está activo.

**Íconos:** cada botón puede llevar `"symbol"` con un ícono Material de Google (por ejemplo `mic_off`, `calendar_month`, `bedtime`; los disponibles están en `static/symbols.js`), una imagen o un emoji en `"icon"`. Con `"color"` en `blue`, `red`, `yellow` o `green`, el ícono va dentro de un fondo suave de ese color.

Otras opciones: `columns` (botones por fila), `theme` (`ios` es oscuro, estilo iPadOS, y es el que viene por defecto; `google` es claro y cálido; `auto` usa google de 7 a 19 h e ios el resto del día), `widgets` (qué tarjetas mostrar a la izquierda: `clock`, `calendar`, `music`, `pomodoro`, `stats`), `weather` (ciudad y coordenadas), `clocks` (relojes mundiales con zona horaria), `pomodoro` (minutos de foco y de descanso). Podés agregar todas las páginas que quieras.

## Calendario de Google 📅

1. En la compu, entrá a calendar.google.com → ⚙️ **Configuración**.
2. En la columna izquierda, hacé clic en tu calendario → **Integrar el calendario**.
3. Copiá la **Dirección secreta en formato iCal** (termina en `.ics`).
4. Pegala en `config.json`, en `calendar` → `ics_urls`, reemplazando el texto que dice "PEGÁ ACÁ…". Podés poner varias, separadas por coma, entre comillas.
5. Recargá la página en el iPad.

Vas a ver la próxima reunión con cuenta regresiva en la columna izquierda (se pone roja cuando faltan menos de 10 min) y la página **Agenda** con los próximos 7 días. El botón **Unirme** abre el Meet, Zoom o Teams del evento en la Mac. Los eventos que rechazaste no aparecen si tu mail está en `my_email`. Se actualiza cada 5 minutos.

⚠️ Ese link da acceso de lectura a tu calendario: no lo compartas.

## Claude rápido ✳️

En la página **Claude** escribí, o tocá el 🎤 del teclado del iPad para dictar, y elegí:
- **Preguntar acá:** la respuesta aparece en el iPad. Usa **Claude Code** de tu Mac (`claude -p`), o sea tu plan de Claude, sin costo extra. Se ejecuta en una carpeta temporal vacía y sin permisos para correr comandos ni editar archivos.
- **Abrir en la Mac:** abre claude.ai en el navegador de la Mac con la pregunta ya cargada.

Los **atajos** usan lo que tengas copiado en la Mac (`{clipboard}`) o lo que escribiste (`{texto}`). Editá o agregá los tuyos en `config.json` → `claude` → `presets`. En `model` podés fijar un modelo, por ejemplo `"sonnet"`.

Si Claude Code no está en una ruta estándar, poné la ruta en `claude` → `cli_path`.

## Aprobar permisos de Claude Code desde el iPad ✅

Cuando Claude Code (en la Terminal) necesita permiso para correr un comando, editar un archivo o usar una herramienta, el pedido aparece en la pestaña **Claude** del iPad, abajo de todo, con **Permitir** y **Denegar**. El iPad te avisa con un banner (tocalo para ir directo) y un globito rojo en la pestaña.

Para activarlo, una sola vez:

```bash
python3 hooks/instalar_hook_claude.py
```

Eso agrega un hook `PermissionRequest` en `~/.claude/settings.json`, sin tocar el resto de tu configuración y guardando una copia antes. Para sacarlo: `python3 hooks/instalar_hook_claude.py --quitar`. Las sesiones de Claude Code que ya estaban abiertas lo toman al reiniciarlas.

Cómo se comporta:
- Si el iPad **no está mostrando padito** (pantalla apagada, otra app), no espera nada: Claude Code te pregunta en la Terminal como siempre.
- Si padito está apagado, también pregunta en la Terminal.
- Si no respondés en el iPad, después de 90 segundos (`approvals.timeout` en `config.json`) vuelve a preguntar en la Terminal.
- **Responder en la Mac** suelta el pedido a la Terminal en el acto.
- Solo el hook de tu propia Mac (con una clave guardada en `.hook_token`) puede crear pedidos, y solo un iPad emparejado puede responderlos.

## Compartir (portapapeles) 📋

- **Del iPad a la Mac:** pegá o escribí texto y tocá "Mandar a la Mac". Queda copiado, listo para ⌘V.
- **Fotos o archivos:** se guardan en `~/Downloads/padito/`. Si es JPG o PNG, además queda en el portapapeles de la Mac.
- **De la Mac al iPad:** "Traer lo que copié en la Mac" muestra el texto (botón "Copiar acá") o la imagen (mantenela apretada para guardarla).

## Ventanas (Rectangle) 🪟

La página **Ventanas** usa Rectangle por su URL (`rectangle://execute-action?name=…`). Actúa sobre la ventana que tengas al frente en la Mac. Otras acciones posibles: `top-half`, `bottom-half`, `top-left`, `top-right`, `bottom-left`, `bottom-right`, `almost-maximize`, `maximize-height`, `larger`, `smaller`, `center-third`, entre otras.

## Seguridad

- Solo responde a dispositivos que emparejaste con el PIN. El PIN cambia cada vez que arrancás el servidor. Después de 5 intentos fallidos bloquea esa IP por un minuto, y después de 30 en total apaga el emparejamiento hasta que lo reinicies.
- El iPad nunca manda comandos: solo dice "apreté el botón 3 de la página 1", y la Mac ejecuta lo que dice **su** `config.json`.
- Para olvidar todos los dispositivos emparejados: `python3 server.py --forget`.
- Va por HTTP dentro de tu red local. No lo uses en Wi-Fi públicas.

## Que arranque solo al prender la Mac (opcional)

Ajustes del Sistema → General → Ítems de inicio → **+** → elegí `iniciar.command`.

## Limitaciones conocidas

- La música se lee de las apps Spotify y Music, o de Spotify web / YouTube Music en Chrome, Brave, Edge o Safari (desde el título de la pestaña). La tapa del disco en el navegador requiere activar en Chrome: Ver → Desarrollador → Permitir JavaScript de eventos de Apple.
- Play, siguiente y anterior usan las teclas multimedia del sistema cuando no hay una app de escritorio abierta.
- Lo único que sale a internet: el clima (Open-Meteo, gratis, sin API key), tu calendario (el link .ics) y Claude cuando le preguntás.

## Créditos

Íconos: [Material Symbols](https://github.com/google/material-design-icons) de Google, licencia Apache 2.0.

## Licencia

MIT © Pablo Guzzi. Hecho con ayuda de Claude.
