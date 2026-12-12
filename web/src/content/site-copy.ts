/**
 * Copy for the Astro pages. Strings shared with the browser demo stay in
 * `lib/i18n.ts`; a test keeps both tables in step across languages.
 */

import type { Lang } from "../lib/i18n";

const es = {
  skip: "Saltar al contenido",
  nav: { label: "Principal", home: "Inicio", download: "Descargar", guide: "Guía", demo: "Demo", repo: "GitHub" },
  meta: {
    home: {
      title: "MirrorLab · Cámara virtual con gestos para Windows, macOS y Linux",
      description:
        "Cámara virtual gratis para Zoom, Meet y Teams: desenfoca el fondo, te encuadra, ajusta la luz y se controla con gestos. Funciona en tu equipo, sin subir vídeo. Windows, macOS y Linux.",
    },
    download: {
      title: "Descargar MirrorLab para Windows, macOS y Linux",
      description:
        "Instaladores de MirrorLab para Windows 10 o superior, macOS 12 o superior (chip Apple) y Ubuntu 22.04 o superior, con sumas SHA-256.",
    },
    guide: {
      title: "Guía de instalación de MirrorLab por sistema",
      description:
        "Cómo preparar la cámara virtual en Windows, macOS y Linux, dar permisos de cámara y resolver problemas con mirrorlab doctor.",
    },
    demo: {
      title: "Demo de MirrorLab en el navegador",
      description:
        "Prueba la detección de cara y manos y los filtros de MirrorLab en tu navegador. El vídeo no sale de tu equipo.",
    },
  },
  home: {
    title: "Cierra la cámara con la mano abierta.",
    lead: "MirrorLab es una cámara virtual para Zoom, Meet y Teams. Desenfoca el fondo, te mantiene encuadrado y se controla con las manos.",
    primary: "Descargar la app",
    secondary: "Probar en el navegador",
    terms: "Gratis y de código abierto. Sin cuenta. Funciona en tu CPU.",
    mediaAlt:
      "Vídeo de presentación narrado de MirrorLab Studio: vista previa en directo, fondos, cubierta de privacidad y gestos de mano",
    videoAriaLabel: "Vídeo de presentación narrado de MirrorLab Studio en español",
    videoPlay: "Reproducir vídeo con voz",
    videoCaption: "Presentación con voz de MirrorLab Studio: desenfoque de fondo, cubierta de privacidad y gestos en directo.",
    videoFallback: "Descargar vídeo de presentación (MP4)",
    seeAppTitle: "Así es la app",
    seeAppLead: "Capturas reales de MirrorLab Studio en escritorio: vista previa a la izquierda y controles ordenados por pestañas a la derecha.",
    seeAppShots: [
      {
        src: "/media/app-studio-look.jpg",
        title: "Aspecto y mejoras",
        caption: "Preajustes, cinco modos de fondo e interruptores de encuadre, luz y gestos.",
        alt: "Captura de MirrorLab Studio en la pestaña Aspecto: vista previa a la izquierda con fondo desenfocado y barra de estado EN VIVO; panel derecho con preajuste, mosaicos de fondo y mejoras.",
      },
      {
        src: "/media/app-studio-cover.jpg",
        title: "Privacidad y reacciones",
        caption: "Cubre la cámara con tu propio mensaje, lanza reacciones o guarda una captura.",
        alt: "Captura de MirrorLab Studio con la cámara tapada: tarjeta oscura con texto centrado en la vista previa, pestaña Privacidad con editor de mensaje, botones de reacciones y estado TAPADA.",
      },
      {
        src: "/media/app-studio-backgrounds.jpg",
        title: "Fondos en tiempo real",
        caption: "Cambia entre desenfoque, imagen local, pantalla verde o fondo negro sin GPU dedicada.",
        alt: "Captura de MirrorLab Studio mostrando los controles de fondo en tiempo real junto a la vista previa en directo.",
      },
    ],
    tryDemoTitle: "Prueba Studio en tu navegador",
    tryDemoLead: "La misma interfaz de escritorio funcionando en tu navegador con cámara local: fondos, cubierta de privacidad con tu texto y control por gestos.",
    tryDemoLink: "Abrir demo completa y más efectos",
    whyTitle: "En una reunión tienes las manos libres, no el teclado",
    why: [
      "Alguien entra en la habitación, quieres taparte un momento y la ventana de la cámara está detrás de tres más. Buscarla con el ratón es el problema.",
      "Los efectos habituales piden además una plataforma concreta, una GPU NVIDIA, una escena de OBS con un plugin o un servicio que solo existe en Linux. MirrorLab es la versión pequeña: la misma app en los tres sistemas, solo con CPU.",
    ],
    holdTitle: "Mantén el gesto un momento y actúa",
    holdLead:
      "Cada gesto tiene que sostenerse antes de hacer nada, así que uno hecho mientras hablas no dispara. La barra muestra cuánto tiempo.",
    privacyTitle: "Tu habitación no se escapa por error",
    privacy: [
      { title: "Nada sale del equipo", body: "El único acceso a la red es la descarga de los modelos de visión, una sola vez." },
      { title: "Si la máscara falla, se desenfoca todo", body: "Tu habitación nunca se muestra mientras crees que está oculta." },
      { title: "Obturador cerrado, cero píxeles", body: "Con los modos de tarjeta o negro, la imagen cubierta no contiene nada de la cámara." },
      { title: "Una cámara perdida no te congela", body: "Tras 1,5 s sin fotogramas la salida pasa a la cubierta y se reintenta la cámara." },
    ],
    compareTitle: "Cuándo te conviene otra cosa",
    compareHeads: { tool: "Opción", better: "Elígela si", limit: "A cambio" },
    compare: [
      {
        tool: "MirrorLab",
        better: "Quieres control por gestos y la misma app en Windows, macOS y Linux, sin GPU.",
        limit: "El modelo de máscara es pequeño: puede verse un halo en el pelo. Necesita OBS o v4l2loopback.",
      },
      {
        tool: "NVIDIA Broadcast",
        better: "Tienes una GPU NVIDIA compatible en Windows y quieres mejor recorte y supresión de ruido.",
        limit: "No sirve sin esa GPU, ni en macOS o Linux.",
      },
      {
        tool: "OBS con un plugin de fondo",
        better: "Ya usas OBS y quieres montar escenas, directos y grabaciones.",
        limit: "Hay que preparar y mantener la escena y el plugin.",
      },
      {
        tool: "Efectos del sistema (macOS, Windows Studio Effects)",
        better: "Tu equipo los admite y te basta con lo que traen.",
        limit: "Dependen del hardware, no existen en Linux y no son configurables como un perfil.",
      },
    ],
    ctaTitle: "Pruébalo en tu próxima llamada",
    ctaBody: "Descarga el instalador, enciende la cámara y elige MirrorLab en tu videollamada.",
  },
  download: {
    title: "Descargar MirrorLab",
    lead: "Elige tu sistema. Todos los archivos están en la última versión publicada en GitHub.",
    detected: "Parece que es tu sistema",
    get: "Ir a la descarga",
    filesTitle: "Todos los archivos",
    filesNote: "<version> es el número de la versión publicada.",
    fileHeads: { file: "Archivo", system: "Sistema" },
    files: [
      { file: "MirrorLab-<version>-windows-setup.exe", system: "Windows 10 o superior, instalador" },
      { file: "MirrorLab-<version>-windows-portable.zip", system: "Windows 10 o superior, portátil" },
      { file: "MirrorLab-<version>-macos-arm64.dmg", system: "macOS 12 o superior, chip Apple" },
      { file: "mirrorlab_<version>_amd64.deb", system: "Ubuntu 22.04 o superior, x86-64" },
      { file: "MirrorLab-<version>-linux-x86_64.tar.gz", system: "Linux x86-64, archivo" },
      { file: "SHA256SUMS.txt", system: "Sumas de verificación" },
    ],
    verifyTitle: "Comprueba la descarga",
    verifyLead: "Compara la suma de tu archivo con la que aparece en SHA256SUMS.txt.",
    attest: "Cada versión incluye además procedencia de compilación:",
    firstRunTitle: "La primera vez que la abres",
    firstRun: {
      windows: "Instala OBS Studio para que Zoom, Meet y Teams tengan una cámara «OBS Virtual Camera». Una cámara nativa experimental para Windows 11 llegará en la 3.0.",
      macos: "La app no está notarizada: haz clic derecho sobre ella y elige Abrir. Necesita OBS Studio 30 o superior para la cámara.",
      linux: "Instala v4l2loopback-dkms para la cámara virtual. El paquete .deb se instala con apt.",
    },
    guideLink: "Guía paso a paso",
  },
  guide: {
    title: "Prepara la cámara virtual",
    lead: "El sistema operativo necesita un dispositivo de cámara y una aplicación no puede crearlo sola. Se prepara una vez.",
    jump: "Elige tu sistema",
    permissionsTitle: "Permiso de cámara",
    permissions: {
      windows: "Abre Configuración, Privacidad y seguridad, Cámara, y permite el acceso a las aplicaciones de escritorio.",
      macos: "Abre Ajustes del Sistema, Privacidad y seguridad, Cámara, y activa MirrorLab o tu terminal.",
      linux: "Tu usuario necesita acceso a /dev/video*. En la mayoría de distribuciones basta con pertenecer al grupo video.",
    },
    pythonTitle: "Desde el código fuente",
    troubleTitle: "Si algo no funciona",
    troubleLead: "En una instalación desde el código, este comando revisa el equipo y escribe la solución exacta de lo que falte.",
    troubles: [
      { q: "Zoom o el navegador no muestran la cámara", a: "En Linux, carga v4l2loopback con exclusive_caps=1. En Windows y macOS, comprueba que OBS está instalado y reinicia la aplicación de videollamada." },
      { q: "La cámara virtual está ocupada", a: "Solo un programa puede usar la cámara virtual de OBS. Cierra OBS mientras MirrorLab funciona." },
      { q: "Todo el fotograma sale desenfocado en Linux", a: "Falta el runtime de OpenGL ES: sudo apt install libegl1 libgles2." },
      { q: "Quiero probar sin cámara virtual", a: "Ejecuta mirrorlab cam --output none --preview --profile meeting para verlo en una ventana local." },
      { q: "El equipo no tiene conexión", a: "Los modelos se descargan la primera vez. mirrorlab models --status indica cuáles faltan." },
    ],
    docs: "Documentación completa",
  },
  demo: { title: "MirrorLab en el navegador", loading: "Cargando la demo…", noScript: "La demo necesita JavaScript." },
  notFound: { title: "Esta página no existe", body: "Puede que se haya movido.", home: "Volver a MirrorLab" },
};

export type SiteCopy = typeof es;

const en: SiteCopy = {
  skip: "Skip to content",
  nav: { label: "Main", home: "Home", download: "Download", guide: "Guide", demo: "Demo", repo: "GitHub" },
  meta: {
    home: {
      title: "MirrorLab · Virtual camera with gestures for Windows, macOS, Linux",
      description:
        "A free virtual camera for Zoom, Meet and Teams: it blurs your background, keeps you framed, fixes your lighting and obeys hand gestures. Runs on your machine, uploads no video.",
    },
    download: {
      title: "Download MirrorLab for Windows, macOS and Linux",
      description:
        "MirrorLab installers for Windows 10 or later, macOS 12 or later (Apple silicon) and Ubuntu 22.04 or later, with SHA-256 checksums.",
    },
    guide: {
      title: "MirrorLab install guide for each system",
      description:
        "Set up the virtual camera on Windows, macOS and Linux, grant camera permission and fix problems with mirrorlab doctor.",
    },
    demo: {
      title: "MirrorLab demo in your browser",
      description: "Try MirrorLab's face and hand detection and filters in your browser. The video never leaves your machine.",
    },
  },
  home: {
    title: "Close the camera with an open hand.",
    lead: "MirrorLab is a virtual camera for Zoom, Meet and Teams. It blurs your background, keeps you framed and is driven by your hands.",
    primary: "Download the app",
    secondary: "Try it in the browser",
    terms: "Free and open source. No account. Runs on your CPU.",
    mediaAlt:
      "Narrated introduction video of MirrorLab Studio showing live preview, backgrounds, privacy cover and hand gestures",
    videoAriaLabel: "Narrated introduction video of MirrorLab Studio in English",
    videoPlay: "Play narrated video",
    videoCaption: "Narrated tour of MirrorLab Studio: background blur, privacy cover and live hand gestures.",
    videoFallback: "Download introduction video (MP4)",
    seeAppTitle: "See the app",
    seeAppLead: "Real captures of MirrorLab Studio on the desktop: live preview on the left, tabbed controls on the right.",
    seeAppShots: [
      {
        src: "/media/app-studio-look.jpg",
        title: "Look & enhancements",
        caption: "Presets, five background tiles and switches for framing, light and gestures.",
        alt: "Screenshot of MirrorLab Studio on the Look tab: live blurred preview on the left with LIVE status pill, right panel with preset selector, background tiles and enhancement switches.",
      },
      {
        src: "/media/app-studio-cover.jpg",
        title: "Privacy & reactions",
        caption: "Cover the camera with your own message, float reactions or save a snapshot.",
        alt: "Screenshot of MirrorLab Studio in the covered state: dark cover card with centred text in the preview, Privacy tab with cover message input, reaction buttons and COVERED status pill.",
      },
      {
        src: "/media/app-studio-backgrounds.jpg",
        title: "Live backgrounds",
        caption: "Switch between blur, a local image, green screen or black without a dedicated GPU.",
        alt: "Screenshot of MirrorLab Studio showing real-time background controls alongside the live camera preview.",
      },
    ],
    tryDemoTitle: "Try Studio in your browser",
    tryDemoLead: "The same desktop layout running right in your browser: live backgrounds, privacy cover with your own message and hand-gesture control.",
    tryDemoLink: "Open full demo & more effects",
    whyTitle: "In a meeting your hands are free and the keyboard is not",
    why: [
      "Someone walks in, you want to disappear for a moment, and the camera window is behind three others. Hunting for it with the mouse is the problem.",
      "The usual effects also ask for one specific platform, an NVIDIA GPU, an OBS scene with a plugin, or a Linux-only daemon. MirrorLab is the small version: the same app on all three systems, CPU only.",
    ],
    holdTitle: "Hold a gesture for a moment and it acts",
    holdLead:
      "Every gesture has to be held before it does anything, so one you make while talking triggers nothing. The bar shows how long.",
    privacyTitle: "Your room does not slip out by accident",
    privacy: [
      { title: "Nothing leaves the machine", body: "The only network access is the one-time download of the vision models." },
      { title: "If the mask fails, everything blurs", body: "Your room is never passed through while you believe it is hidden." },
      { title: "A closed shutter shows no camera pixels", body: "In the card and black modes, the covered picture contains nothing from your camera." },
      { title: "A lost camera does not freeze on you", body: "After 1.5 s without frames the output becomes the cover and the camera is retried." },
    ],
    compareTitle: "When something else suits you better",
    compareHeads: { tool: "Option", better: "Pick it if", limit: "The trade-off" },
    compare: [
      {
        tool: "MirrorLab",
        better: "You want gesture control and one app on Windows, macOS and Linux, with no GPU.",
        limit: "The mask model is small, so hair can show a halo. Needs OBS or v4l2loopback.",
      },
      {
        tool: "NVIDIA Broadcast",
        better: "You have a supported NVIDIA GPU on Windows and want better matting and noise removal.",
        limit: "No use without that GPU, or on macOS and Linux.",
      },
      {
        tool: "OBS with a background plugin",
        better: "You already use OBS and want scenes, streaming and recording.",
        limit: "You set up and maintain the scene and the plugin.",
      },
      {
        tool: "Built-in effects (macOS, Windows Studio Effects)",
        better: "Your hardware supports them and what they offer is enough.",
        limit: "Hardware dependent, absent on Linux, and not scriptable as a profile.",
      },
    ],
    ctaTitle: "Try it on your next call",
    ctaBody: "Download the installer, turn the camera on and pick MirrorLab in your meeting.",
  },
  download: {
    title: "Download MirrorLab",
    lead: "Pick your system. Every file is in the latest release on GitHub.",
    detected: "This looks like your system",
    get: "Go to the download",
    filesTitle: "All files",
    filesNote: "<version> is the number of the published release.",
    fileHeads: { file: "File", system: "System" },
    files: [
      { file: "MirrorLab-<version>-windows-setup.exe", system: "Windows 10 or later, installer" },
      { file: "MirrorLab-<version>-windows-portable.zip", system: "Windows 10 or later, portable" },
      { file: "MirrorLab-<version>-macos-arm64.dmg", system: "macOS 12 or later, Apple silicon" },
      { file: "mirrorlab_<version>_amd64.deb", system: "Ubuntu 22.04 or later, x86-64" },
      { file: "MirrorLab-<version>-linux-x86_64.tar.gz", system: "Linux x86-64, archive" },
      { file: "SHA256SUMS.txt", system: "Checksums" },
    ],
    verifyTitle: "Verify the download",
    verifyLead: "Compare your file's checksum with the one listed in SHA256SUMS.txt.",
    attest: "Every release also carries build provenance:",
    firstRunTitle: "The first time you open it",
    firstRun: {
      windows: "Install OBS Studio so Zoom, Meet and Teams get an “OBS Virtual Camera”. An experimental native camera for Windows 11 is coming in 3.0.",
      macos: "The app is not notarised: right-click it and choose Open. It needs OBS Studio 30 or later for the camera.",
      linux: "Install v4l2loopback-dkms for the virtual camera. Install the .deb package with apt.",
    },
    guideLink: "Step-by-step guide",
  },
  guide: {
    title: "Set up the virtual camera",
    lead: "The operating system needs a camera device and an app cannot create one by itself. You set it up once.",
    jump: "Pick your system",
    permissionsTitle: "Camera permission",
    permissions: {
      windows: "Open Settings, Privacy & security, Camera, and allow desktop apps to access it.",
      macos: "Open System Settings, Privacy & Security, Camera, and turn on MirrorLab or your terminal.",
      linux: "Your user needs access to /dev/video*. On most distributions, membership of the video group is enough.",
    },
    pythonTitle: "From source",
    troubleTitle: "If something does not work",
    troubleLead: "On a source install, this command checks the machine and prints the exact fix for anything missing.",
    troubles: [
      { q: "Zoom or the browser does not list the camera", a: "On Linux, load v4l2loopback with exclusive_caps=1. On Windows and macOS, check OBS is installed and restart the call app." },
      { q: "The virtual camera is busy", a: "Only one program can own OBS's virtual camera. Keep OBS closed while MirrorLab runs." },
      { q: "The whole frame is blurred on Linux", a: "The OpenGL ES runtime is missing: sudo apt install libegl1 libgles2." },
      { q: "I want to try it without a virtual camera", a: "Run mirrorlab cam --output none --preview --profile meeting to see it in a local window." },
      { q: "The machine is offline", a: "The models download the first time. mirrorlab models --status lists what is missing." },
    ],
    docs: "Full documentation",
  },
  demo: { title: "MirrorLab in your browser", loading: "Loading the demo…", noScript: "The demo needs JavaScript." },
  notFound: { title: "This page does not exist", body: "It may have moved.", home: "Back to MirrorLab" },
};

export const COPY: Record<Lang, SiteCopy> = { es, en };
