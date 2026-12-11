# MirrorLab

**Una cámara virtual para videollamadas, controlada con tus manos.** Desenfoque y reemplazo
de fondo, encuadre automático, exposición medida sobre tu rostro y un obturador de privacidad,
publicados como una cámara que Zoom, Meet, Teams, Discord, OBS y tu navegador pueden
seleccionar. Una aplicación de escritorio para **Windows, macOS y Linux** que funciona en la
CPU, en tu máquina.

[English](README.md) | [Español](README.es.md) | [Sitio web](https://mirrorlabapp.web.app/) | [Descargar](https://github.com/TrinaxCode/mirrorlab/releases/latest)

[![CI](https://github.com/TrinaxCode/mirrorlab/actions/workflows/ci.yml/badge.svg)](https://github.com/TrinaxCode/mirrorlab/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)](LICENSE)
[![Python 3.9–3.12](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.11%20%7C%203.12-3776ab?style=flat-square)](pyproject.toml)
[![Estado: beta](https://img.shields.io/badge/status-beta-f0a020?style=flat-square)](CHANGELOG.md)
[![Versión](https://img.shields.io/github/v/release/TrinaxCode/mirrorlab?style=flat-square&color=e8421a)](https://github.com/TrinaxCode/mirrorlab/releases/latest)
[![Plataformas](https://img.shields.io/badge/plataformas-Windows%20%7C%20macOS%20%7C%20Linux-444?style=flat-square)](#descarga)
[![Web](https://img.shields.io/badge/web-mirrorlabapp.web.app-e8421a?style=flat-square)](https://mirrorlabapp.web.app/)

<p align="center">
  <img src="docs/media/desktop-demo-es.gif" alt="La app de escritorio de MirrorLab: vista previa en vivo, un corazón que flota sobre la imagen y la cámara tapada con un gesto" width="860">
</p>

```console
$ mirrorlab doctor                       # ¿está lista esta máquina? si no, te indica la solución exacta
$ mirrorlab cam --profile meeting        # desenfoque + encuadre automático + luz de estudio, publicado como cámara
$ mirrorlab ctl privacy                  # desde otra terminal o un atajo de teclado: cubre la cámara
```

Mantén la palma abierta durante 1,6 segundos y la cámara se cubre. Mantén el pulgar en alto y
un pulgar arriba flota sobre tu imagen para las demás personas de la llamada. Sin mouse, sin
ventanas que buscar en medio de una reunión.

---

## Novedades en 3.0

- **Núcleo de estudio más fiable:** las excepciones del pipeline ya no detienen la salida de la
  cámara, una cámara perdida se reabre en un hilo en segundo plano con retroceso exponencial,
  las máscaras de segmentación obsoletas fallan de forma segura tras 5 fotogramas fallidos o
  0,5 s, los problemas en tiempo de ejecución se notifican como incidencias de salud
  estructuradas, y Linux detecta los dispositivos `v4l2loopback` creados con
  `card_label="MirrorLab"`.
- **Aplicación de escritorio mejorada:** preajustes en un clic que respetan `studio.json`,
  nombres reales de cámara del sistema operativo con actualización, selector de dispositivo de
  salida en Linux y Windows 11, insignias de salud integradas con diálogo *Cómo solucionarlo*,
  cierre sin bloqueos, y bandeja del sistema + atajos globales opcionales mediante
  `pip install "mirrorlab[desktop-extras]"` ([docs/DESKTOP.md](docs/DESKTOP.md)).
- **Máscara de persona más nítida y benchmark público:** preservación de probabilidad suave,
  cierre de huecos solo en el núcleo, poda de fragmentos para varias personas, filtro guiado
  por luminancia rápido, suavizado temporal adaptable al movimiento, modelo opcional
  `multiclass` y un script de benchmark reproducible ([docs/BENCHMARK.md](docs/BENCHMARK.md)).
- **Cámara virtual nativa experimental para Windows 11:** backend con licencia MIT basado en
  `MFCreateVirtualCamera` (`native/windows-vcam/`) sin OBS ni dependencias GPL — compilado en
  CI para x64 y ARM64, aún sin firma de código ni validación en hardware.
- **Sitio web reconstruido en Astro y manifiestos de distribución:** sitio estático más rápido
  con descargas con detección de SO, guías de instalación por sistema y demo en el navegador
  como isla React en [mirrorlabapp.web.app](https://mirrorlabapp.web.app/), además de
  plantillas listas para enviar de Homebrew Cask, winget y Flathub en `packaging/`.

---

## Descarga

Descarga el instalador de tu sistema desde la
[última versión](https://github.com/TrinaxCode/mirrorlab/releases/latest) o desde el
[sitio web de MirrorLab](https://mirrorlabapp.web.app/download/) (con detección automática del
sistema y guías por plataforma). Cada versión publica el SHA-256 de todos los archivos en
`SHA256SUMS.txt`.

| Sistema | Archivo | Notas |
| --- | --- | --- |
| **Windows 10+** (64 bits) | `MirrorLab-<versión>-windows-setup.exe`, o `…-windows-portable.zip` | Instala [OBS Studio](https://obsproject.com) para usar *OBS Virtual Camera*. En **Windows 11**, también existe una **cámara virtual nativa experimental** (sin OBS) en [`native/windows-vcam/`](native/windows-vcam/README.md) y en los artefactos de CI (sin firma y aún sin validación en hardware). |
| **macOS 12+** (Apple silicon) | `MirrorLab-<versión>-macos-arm64.dmg` | Aún sin notarizar: la primera vez, clic derecho sobre la app y *Abrir*. Necesita OBS 30+ para la cámara. |
| **Linux** (Ubuntu 22.04+, x86-64) | `mirrorlab_<versión>_amd64.deb`, o `MirrorLab-<versión>-linux-x86_64.tar.gz` | Para la cámara virtual: `sudo apt install v4l2loopback-dkms`. |

> **Manifiestos de gestores de paquetes listos, aún no publicados.** Las plantillas para
> **Homebrew Cask** (`packaging/homebrew/`), **winget** (`packaging/winget/`) y **Flathub**
> (`packaging/flatpak/`) están listas en este repositorio (ver
> [packaging/README.md](packaging/README.md)), pero todavía no se han enviado a los
> repositorios oficiales.

Abre **MirrorLab**, elige un **preajuste** (*Reunión*, *Stream*, *Privacidad*, *Limpio* o tus
propios perfiles de `studio.json`), pulsa *Encender cámara* y selecciona **MirrorLab** como
cámara en tu videollamada. La app muestra los nombres reales de las cámaras del sistema, un
selector de dispositivo de salida en Linux y Windows 11, e insignias de salud con un diálogo
*Cómo solucionarlo* cuando falta algo o algún componente se degrada, en lugar de fallar en
silencio.

<p align="center">
  <img src="docs/media/desktop-live-es.png" alt="La ventana de MirrorLab con la vista previa en vivo y los controles de fondo, mejoras, privacidad, reacciones y salida" width="760">
</p>

> **Licencia de los binarios.** Los instaladores incluyen `pyvirtualcam` (GPL-2.0), así que las
> **descargas se distribuyen bajo GPL-2.0**. El código fuente de este repositorio sigue siendo
> MIT, y tanto el extra `vcam` (GPL-2.0) como `desktop-extras` (LGPL-3.0, para bandeja del
> sistema y atajos globales) siguen siendo opcionales si instalas desde el código. Detalles en
> [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

La app también está disponible como comando (ver [docs/DESKTOP.md](docs/DESKTOP.md)): `mirrorlab desktop` (o `mirrorlab-studio`) abre la
misma ventana desde una instalación desde el código. Instala
`pip install "mirrorlab[desktop-extras]"` para habilitar el icono opcional en la bandeja del
sistema y los atajos globales (`Ctrl+Alt+P` privacidad, `Ctrl+Alt+B` siguiente fondo,
`Ctrl+Alt+C` encender/apagar cámara).

---

## Por qué existe

Las formas habituales de obtener estos efectos tienen un costo: una aplicación específica de
cada plataforma (NVIDIA Broadcast, Studio Light de Apple, Windows Studio Effects), una GPU
NVIDIA, una configuración de OBS con un plugin y una escena, o un daemon solo para Linux.
MirrorLab es la versión pequeña y programable: un solo `pip install`, solo CPU, el mismo
comando en los tres sistemas y una base de código pequeña que puedes leer.

Lo que añade más allá del desenfoque es la **superficie de control**. En una reunión tienes las
manos libres y el teclado no, por lo que los efectos se controlan con gestos de la mano con un
tiempo de sostenimiento (para que un gesto hecho mientras conversas no active nada) y con un
comando `ctl` que puedes asignar a cualquier atajo de teclado.

No pretende superar en acabado a las aplicaciones dedicadas. La máscara de la persona se
ejecuta en CPU sin una red pesada de matting (combinando un filtro de bordes guiado por
luminancia con el modelo predeterminado rápido `selfie` o el opcional `multiclass`), y en
Windows 10 y macOS sigues necesitando OBS instalado para proporcionar el dispositivo de cámara
(Windows 11 también dispone de una cámara virtual nativa experimental sin OBS). Consulta
[Limitaciones](#limitaciones).

---

## Instalación desde el código

¿Prefieres la línea de comandos, o quieres modificarlo? Todo lo que hace la app también es un comando.

```bash
git clone https://github.com/TrinaxCode/mirrorlab.git
cd mirrorlab
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[vcam]"
# Opcional: icono en la bandeja del sistema y atajos globales (LGPL-3.0, carga diferida)
pip install -e ".[desktop-extras]"
mirrorlab doctor
```

`mirrorlab doctor` revisa Python, OpenCV y MediaPipe, qué modelos están en caché y si hay una
cámara virtual disponible, e imprime el comando exacto para cualquier cosa que falte. Ejecuta
`mirrorlab doctor --json` al abrir un reporte de error; en la aplicación de escritorio, los
problemas en ejecución también aparecen como insignias de salud con un diálogo *Cómo
solucionarlo*. La primera ejecución descarga unos 12 MB de modelos.

> **Todavía no está en PyPI.** Instala desde el código fuente como se indica arriba. La
> publicación en PyPI está en el [roadmap](ROADMAP.md).

El extra `vcam` instala [pyvirtualcam](https://github.com/letmaik/pyvirtualcam) (**GPL-2.0**),
y `desktop-extras` instala `pystray` y `pynput` (**LGPL-3.0**). Ambos son opcionales y nunca se
instalan por defecto ni con `all`. Sin `vcam` todo funciona, excepto publicar en una cámara de
`pyvirtualcam` (`--output none` aún te permite previsualizar, y Windows 11 cuenta además con la
cámara nativa experimental con licencia MIT).

El sistema operativo también necesita un dispositivo de cámara virtual:

| Sistema | Configuración única |
| --- | --- |
| **Linux** | `sudo apt install v4l2loopback-dkms` y luego `sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="MirrorLab" exclusive_caps=1` |
| **macOS** | Instala [OBS Studio](https://obsproject.com) 30+, haz clic en *Start Virtual Camera* y luego en *Stop Virtual Camera* una vez, y cierra OBS. |
| **Windows** | Instala [OBS Studio](https://obsproject.com) (*OBS Virtual Camera*), o en **Windows 11** prueba la cámara virtual nativa experimental ([`native/windows-vcam/README.md`](native/windows-vcam/README.md), sin OBS, sin firma y aún sin validación en hardware). |

Las instrucciones completas por plataforma, incluidos los permisos de cámara, están en
[docs/STUDIO.md](docs/STUDIO.md#setting-up-a-virtual-camera).

### Versiones de dependencias conocidas como funcionales

Si alguna versión de MediaPipe o NumPy se comporta mal en tu máquina, esta combinación es la
alternativa probada (MediaPipe 1.0.1 aborta dentro del helper de Metal de Apple en algunas
compilaciones de macOS):

```bash
pip install "mediapipe>=0.10.9,<0.11" "numpy<2" "opencv-python<5"
```

Detalles en [docs/CROSS_PLATFORM.md](docs/CROSS_PLATFORM.md#the-dependency-pins).

---

## Uso

```bash
mirrorlab cam --profile meeting                       # desenfoque + encuadre automático + luz de estudio
mirrorlab cam --background replace --bg-image office.jpg
mirrorlab cam --background green --studio-light       # chroma key para OBS
mirrorlab cam --privacy-on-start                      # inicia cubierta; una palma la abre
mirrorlab cam --away-after 10                         # cubre tras 10 s sin nadie en el encuadre
mirrorlab cam --output none --preview                 # pruébalo sin tener una cámara virtual instalada
```

Luego, desde cualquier lugar:

```bash
mirrorlab ctl status
mirrorlab ctl privacy              # alterna el obturador
mirrorlab ctl background blur
mirrorlab ctl react love
```

La configuración vive en un archivo opcional `studio.json`; los perfiles (`meeting`, `stream`,
`privacy`, `clean`, o los tuyos) la agrupan. Cada clave está documentada en
[docs/STUDIO.md](docs/STUDIO.md#settings), y las claves desconocidas producen un error en lugar
de ignorarse en silencio.

### Qué obtienes

| | |
| --- | --- |
| **Fondo** | `blur`, `replace` (tu imagen), `green` o `black`, con filtro de bordes suave guiado por luminancia, suavizado temporal adaptable al movimiento, soporte para varias personas y modelo opcional `multiclass` ([docs/BENCHMARK.md](docs/BENCHMARK.md)) |
| **Encuadre automático** | Paneo y zoom virtuales suaves que mantienen tu rostro en el tercio superior; zona muerta, zoom acotado, vuelve gradualmente cuando te vas |
| **Luz de estudio** | Exposición medida sobre tu rostro y no sobre la habitación, para que una ventana luminosa no te deje oscuro |
| **Obturador de privacidad** | Bajo demanda, por gesto, o automáticamente cuando sales del encuadre |
| **Reacciones** | Íconos de pulgar arriba, corazón y OK flotan sobre la imagen, activados con gestos de la mano |
| **Gestos** | Posturas de la mano con confirmación por sostenimiento, asignadas a cualquiera de las acciones anteriores |
| **App de escritorio** | Vista previa en vivo, preajustes en un clic (`studio.json`), nombres reales de cámaras, selector de salida, insignias de salud, y bandeja del sistema + atajos globales opcionales vía `desktop-extras` ([docs/DESKTOP.md](docs/DESKTOP.md)) |

### Gestos predeterminados

| Gesto | Acción | Sostener |
| --- | --- | --- |
| Palma abierta | alterna el obturador de privacidad | 1,6 s |
| Señal de paz | siguiente fondo | 1,0 s |
| Pulgar arriba | reacción de pulgar arriba | 0,6 s |
| Te quiero | reacción de corazón | 0,6 s |
| OK | reacción OK | 0,6 s |

Todo es reasignable en el archivo de configuración. El funcionamiento del reconocimiento y de la
lógica de confirmación por sostenimiento está en [docs/GESTURES.md](docs/GESTURES.md).

---

## Qué garantiza sobre tu privacidad

Estas garantías están escritas como propiedades que el código mantiene y que las pruebas
verifican ([detalles](docs/STUDIO.md#privacy-model)):

- **Nada sale de la máquina.** El único acceso a la red es la descarga única de modelos.
- **Los efectos de fondo fallan de forma segura.** Si la máscara de la persona no está
  disponible — o si la inferencia falla durante más de 5 fotogramas consecutivos o 0,5 s —,
  todo el fotograma se desenfoca. Tu habitación nunca pasa sin filtro mientras crees que está
  oculta.
- **Un obturador cerrado no muestra píxeles de la cámara** (en los modos `card` y `black`
  predeterminados).
- **Una cámara perdida nunca se congela en tu última imagen.** Tras 1,5 s sin fotogramas, la
  salida pasa a ser la cubierta y la sesión reintenta con la cámara.
- **El canal de control es local y autenticado:** solo loopback, un token aleatorio en un
  archivo que solo tú puedes leer, y un protocolo de líneas que una página web no puede hablar.

---

## Rendimiento

Tasa de salida y costo por fotograma a 1280x720, en un portátil AMD Ryzen 7 5700U (Python 3.12)
que además ejecutaba un escritorio, un navegador y un editor. Tres ejecuciones de 400
fotogramas cada una sobre una entrada fija; el presupuesto de 30 fps es de 33 ms por fotograma.

| Configuración | Salida | Tiempo por fotograma p50 / p95 |
| --- | --- | --- |
| `--profile meeting` (desenfoque, encuadre, luz, gestos) | 29.9 fps | 23 ms / 29-33 ms |
| `--profile meeting --no-gestures` | 29.9 fps | 23 ms / 29 ms |
| `--profile clean` (passthrough) | 30.0 fps | 2.7 ms / 4 ms |

Mide el tuyo con el comando de [docs/STUDIO.md](docs/STUDIO.md#performance), que también
indica qué reducir en una máquina más lenta. Para consultar las mediciones de calidad y
segmentación de máscara (`selfie` frente a `multiclass` en los modos `raw`, `legacy`, `guided`
y `guided+temporal`), consulta [docs/BENCHMARK.md](docs/BENCHMARK.md) o ejecuta
`python scripts/bench_mask.py --synthetic --frames 60`.

---

## Limitaciones

Cosas que son ciertas hoy, para que no las descubras en plena reunión:

- **La versión para macOS es solo para Apple silicon y no está notarizada**, y los instaladores
  de Windows y macOS los produce y verifica con una prueba de humo el CI, no a mano en cada
  versión.
- **Windows 10 y macOS necesitan OBS instalado** para proporcionar el dispositivo de cámara.
  Windows 11 dispone además de una cámara virtual nativa experimental con licencia MIT
  (`native/windows-vcam/`) que no necesita OBS, pero carece de firma y aún no ha sido validada
  en hardware con Windows.
- **La salida de la cámara virtual se prueba con mocks y, para todo lo anterior a ella, con una
  cámara real; no se ejercita contra un dispositivo real de `v4l2loopback`, OBS o Windows Frame
  Server en CI.** Si falla en tu configuración, la salida de `mirrorlab doctor` en un issue es
  la vía más rápida hacia una solución.
- **La máscara está optimizada para CPU.** El refinamiento suave guiado por luminancia y el
  modelo opcional `multiclass` mejoran los bordes ([docs/BENCHMARK.md](docs/BENCHMARK.md)), pero
  el movimiento rápido de las manos y el cabello fino aún pueden mostrar halos en comparación
  con una red de matting en GPU.
- **El encuadre automático es un recorte digital**, por lo que acercar cuesta resolución.
  `max_zoom` lo acota.
- **Sin audio.** La supresión de ruido del micrófono es un problema distinto y queda fuera del
  alcance.
- **Los gestos necesitan una mano visible y buena luz.** Si tu CPU es débil, `--no-gestures` y
  `mirrorlab ctl` ofrecen el mismo control sin seguimiento de manos.

---

## También en este repositorio

**El playground** (`mirrorlab play`) es el MirrorLab original: una ventana en vivo con 54
filtros de video encadenables, 15 efectos de RA, 18 expresiones faciales y 22 gestos de la
mano. Comparte el código de percepción con el estudio y está documentado en
[docs/PLAYGROUND.md](docs/PLAYGROUND.md). **El sitio web y la demo en el navegador** en
[`web/`](web/) están construidos con Astro (portada estática, descargas con detección de SO,
guías por plataforma y la demo del lado del cliente como isla React), alojados en
[mirrorlabapp.web.app](https://mirrorlabapp.web.app/) (Firebase Hosting; español en `/`, inglés
en `/en/`). La analítica está desactivada hasta que la aceptes.

---

## Desarrollo

```bash
make install        # venv + extras de desarrollo
make check          # ruff, black, mypy sobre el paquete studio, y las pruebas
```

El conjunto de pruebas no necesita cámara ni red. La lógica del estudio se prueba con
detectores falsos; un pequeño conjunto de pruebas (`-m slow`) ejecuta los modelos reales de
MediaPipe sobre una fotografía real y se omite cuando los modelos no están disponibles.
CONTRIBUTING.md tiene las convenciones, y [docs/STUDIO.md](docs/STUDIO.md#how-a-frame-is-processed)
tiene el mapa del código.

Para construir los instaladores tú mismo, consulta [packaging/README.md](packaging/README.md).

```
src/mirrorlab/
├── desktop/       la app Tkinter: ventana, hilo de ejecución, preajustes/dispositivos, bandeja, atajos, autocomprobación
├── studio/        la cámara virtual: configuración, estado/salud, pipeline, efectos, control, sesión, mfcam
├── detectors/     rostro / manos / segmentación de MediaPipe (selfie y multiclass, filtro guiado)
├── gestures.py    22 gestos de la mano a partir de reglas geométricas explicables
├── actions.py     gesto → acción con voto por mayoría, tiempo de sostenimiento y liberación
├── camera.py      backends de captura por SO, nombres reales de cámaras, lector con hilos
├── filters/ effects/ render/ app.py     el playground
└── cli.py         comando `mirrorlab`
native/windows-vcam/   cámara virtual nativa experimental para Windows 11 con licencia MIT (C++ / Media Foundation)
packaging/             receta PyInstaller, instaladores, plantillas de manifiestos Homebrew/winget/Flathub
scripts/bench_mask.py  benchmark público en CPU para modelos de segmentación y refinamiento de máscara
web/                   sitio web en Astro e isla de demo en el navegador (español e inglés)
```

---

## Roadmap

Consulta [ROADMAP.md](ROADMAP.md): qué está hecho, qué sigue (publicación en PyPI, una prueba
de integración real con `v4l2loopback`, gestos calibrados) y qué no está planeado a propósito.

## Comunidad

MirrorLab es de código abierto de verdad: el código es MIT, el desarrollo es público y las
decisiones quedan por escrito.

- **Contribuir:** [CONTRIBUTING.md](CONTRIBUTING.md) explica la configuración, las pruebas y la lista
  de revisión de los pull requests; los
  [good first issues](https://github.com/TrinaxCode/mirrorlab/labels/good%20first%20issue) son un buen
  comienzo. Se agradecen las correcciones de texto y las traducciones ([docs/TRANSLATING.md](docs/TRANSLATING.md)).
- **Preguntar o mostrar lo que hiciste:** [Discussions](https://github.com/TrinaxCode/mirrorlab/discussions). Más en [SUPPORT.md](SUPPORT.md).
- **Cómo se toman las decisiones:** [GOVERNANCE.md](GOVERNANCE.md) y los [registros de decisión](docs/adr/).
- **Confía en la descarga:** cada versión publica `SHA256SUMS.txt` y la procedencia de la compilación
  (`gh attestation verify <archivo> --repo TrinaxCode/mirrorlab`); ver [docs/RELEASING.md](docs/RELEASING.md).
- **Seguridad:** informa en privado según [SECURITY.md](SECURITY.md).

## Créditos y licencias

El código de MirrorLab es **MIT**. Está construido sobre [MediaPipe](https://ai.google.dev/edge/mediapipe)
(Apache-2.0), [OpenCV](https://opencv.org/) (Apache-2.0) y [NumPy](https://numpy.org/)
(BSD-3). Los modelos de rostro, manos y segmentación se **descargan en tiempo de ejecución, nunca
se redistribuyen**, y conservan los términos de sus editores. `pyvirtualcam` (GPL-2.0, extra
`vcam`) y `pystray` / `pynput` (LGPL-3.0, extra `desktop-extras`) son extras opcionales que
instalas tú. El inventario completo está en [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

Para citar, usa [CITATION.cff](CITATION.cff). Los reportes de seguridad se envían a través de
[SECURITY.md](SECURITY.md). Contribuciones: [CONTRIBUTING.md](CONTRIBUTING.md) y el
[Código de Conducta](CODE_OF_CONDUCT.md).

---

<p align="center">
  Creado por <a href="https://github.com/TrinaxCode"><strong>TrinaxCode</strong></a>
  (Huascar Ignacio D Trinidad Arguello) · <a href="https://github.com/TrinaxCode/mirrorlab">github.com/TrinaxCode/mirrorlab</a>
</p>

Código fuente MIT © 2026 TrinaxCode. Binarios empaquetados GPL-2.0 (incluyen pyvirtualcam).
