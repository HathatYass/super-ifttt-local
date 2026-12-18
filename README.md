# Super IFTTT Local

Una aplicación de escritorio para automatizar tareas en pequeñas empresas. Le dices cosas como «cuando llegue una factura escaneada a esta carpeta, lee el texto y mándaselo por correo a contabilidad», y el ordenador lo hace solo.

Todo funciona en el ordenador del cliente. No se envía nada a ningún servidor nuestro: no hay cuentas, ni nube, ni telemetría. La licencia también se comprueba sin internet.

Es para Windows 10 y 11 (64 bits). El cliente lo instala con un `Setup.exe` normal, hace doble clic en el icono del escritorio y listo: no tiene que instalar Python ni nada más.

![Editor de reglas](docs/capturas/oficina-plugin-email.png)


## Qué puede hacer

Cada regla tiene tres partes, que se leen de arriba abajo como una frase:

- **Cuándo**: lo que pone en marcha la regla. Puede ser un horario (todos los días laborables a las 19:30), cada cierto tiempo (cada 10 minutos), que llegue un archivo a una carpeta, un atajo de teclado, el arranque de Windows o pulsar un botón.
- **Si** (opcional): condiciones que se comprueban antes. Por ejemplo, «el nombre del archivo empieza por FAC-» o «la extensión es .pdf». Se pueden combinar con «todas» y «alguna».
- **Entonces**: las acciones, en orden. Cada acción puede usar lo que produjeron las anteriores. Por ejemplo, la segunda acción puede mandar por correo el texto que la primera leyó de la imagen.

Acciones disponibles:

- **Archivos y carpetas**: copiar, mover, renombrar, borrar (a la Papelera, así se puede deshacer) y listar.
- **Enviar email**: por el servidor de correo de la empresa, siempre cifrado, con adjuntos.
- **Mostrar notificación**: un aviso de Windows en la esquina de la pantalla.
- **Ejecutar script**: PowerShell, archivos `.bat` o Python, con tiempo límite.
- **Consulta SQLite**: leer o actualizar la base de datos del cliente (por ejemplo, la de su programa de facturación).
- **Petición HTTP**: llamar a una API o a una dirección web.
- **Leer texto de una imagen (OCR)**: en español e inglés, con Tesseract incluido en el instalador.

Cada ejecución queda en el historial: qué la disparó, qué hizo cada paso, cuánto tardó y, si falló, por qué. Los pasos que fallan se pueden reintentar solos.

Tiene dos aspectos que se cambian en cualquier momento: **Oficina**, cálido y tranquilo como una libreta de papel buena, y **Hacker**, negro y verde neón con letra pixelada, como un terminal antiguo.


## Cómo está hecho (en cristiano)

La aplicación tiene tres piezas que hablan entre sí:

1. **La ventana** (`src/`). Es lo que ve el usuario: lista de reglas, editor, historial, contraseñas, licencia y ajustes. Es una página web hecha con Svelte que se muestra dentro de la aplicación.

2. **El armazón** (`src-tauri/`). Un programa pequeño en Rust hecho con Tauri. Abre la ventana, pone el icono en la bandeja del sistema, gestiona los atajos de teclado y los diálogos de Windows (elegir un archivo, confirmar un borrado). También arranca el motor y lo vigila: si el motor se cae, lo vuelve a arrancar.

3. **El motor** (`src-python/`). Es el cerebro, escrito en Python. Guarda las reglas, decide cuándo toca cada una, ejecuta las acciones y lo apunta todo en una base de datos SQLite. Para entregarlo se compila con Nuitka a un `.exe` independiente, así el cliente no necesita Python.

El armazón y el motor se hablan mandándose mensajes de texto (JSON-RPC) por la entrada y la salida del proceso. No se abre ningún puerto de red, así que no hay nada expuesto a la red y el cortafuegos nunca se queja.

Cuando el usuario cierra la ventana, la aplicación sigue en la bandeja, así que las reglas siguen funcionando. Si la aplicación se cierra por cualquier motivo, Windows cierra también el motor automáticamente: nunca se queda un proceso suelto.

### Dónde se guarda cada cosa

- Las reglas, el historial y los ajustes: en `%APPDATA%\SuperIFTTT\superifttt.db`.
- Las **contraseñas** (correo, tokens de APIs): en el Administrador de credenciales de Windows, nunca en la base de datos. Las reglas solo guardan una referencia del tipo `secret://smtp/oficina`. Si una contraseña fuera a aparecer en un registro o en el historial, se sustituye por `[REDACTADO]`.
- La configuración técnica: `%APPDATA%\SuperIFTTT\config.yaml` (nivel de registro, ruta de Python para los scripts `.py`, etc.). Normalmente el usuario no necesita tocarla.

### Seguridad básica

- Una acción no puede tocar las carpetas de la propia aplicación (datos, instalación) ni las carpetas de sistema de Windows. Una regla mal escrita no puede borrar la base de datos ni la licencia.
- Borrar reglas o contraseñas siempre pide confirmación en una ventana de Windows, que la interfaz web no puede saltarse. Lo mismo al guardar una regla que borra o mueve archivos, ejecuta un script o escribe en una base de datos (solo si ese paso es nuevo o ha cambiado).
- Las acciones que pueden modificar o borrar datos van marcadas en el editor.
- Las variables como `{{trigger.file.name}}` traen datos de fuera: el nombre de un archivo que cualquiera puede dejar en una carpeta compartida. Por eso no se aceptan en el SQL, en la ruta del script, en el servidor de correo ni en el dominio de una URL. Para pasar un dato a una consulta SQL se usan los parámetros `?`.
- Las condiciones con expresiones regulares rechazan los patrones que podrían dejar el motor colgado.
- Los atajos de teclado de las reglas tienen que llevar Ctrl, Alt o Win, y no pueden quitarle a Windows combinaciones como Ctrl+C o Alt+F4.
- Una regla no puede vigilar la carpeta de la propia aplicación (se dispararía a sí misma sin parar).
- Las contraseñas deben tener al menos 4 caracteres, para que los registros puedan ocultarlas. También se ocultan cuando aparecen codificadas (en una URL, en base64 o dentro de un JSON).

Cómo avisar de un fallo de seguridad: `SECURITY.md`.


## Licencias y venta

- Al instalarla empieza una **prueba de 14 días**.
- Para activarla, el cliente copia su **código de equipo** desde la pantalla Licencia y te lo manda. Tú generas una clave de licencia con `tools/license-issuer` y se la devuelves. La pega y listo, sin internet.
- La clave queda ligada a ese ordenador, pero tolera cambios pequeños (por ejemplo, cambiar el disco).
- Cada plan tiene límites: número de reglas activas, número de tipos de acción distintos y ejecuciones al día. Se cambian en `tools/license-issuer/issue.py`.
- Si se manipula el reloj del ordenador para alargar la prueba, la aplicación pasa a **modo solo lectura** durante 7 días.
- La fecha de inicio de la prueba se guarda también en el registro de Windows (`HKCU\Software\SuperIFTTT`), y el desinstalador no la borra: desinstalar o borrar la carpeta de datos no da otros 14 días. Es una barrera para el usuario normal, no para alguien que edite el registro a mano.

Cómo crear las claves y emitir licencias está explicado en `tools/license-issuer/README.md`. La clave **privada** no debe entrar nunca en el repositorio: quien la tenga puede generar licencias.


## Trabajar en el proyecto

Necesitas Node 22 con pnpm, Python 3.12 y Rust. Para generar el instalador hace falta Windows.

Instalar dependencias:

```bash
pnpm install
```

```bash
cd src-python && pip install -e ".[dev]"
```

Ver solo la interfaz con datos de ejemplo (no necesita el motor, funciona en cualquier sistema). Se abre en http://localhost:5173:

```bash
pnpm dev:mock
```

Arrancar la aplicación completa en Windows, con el motor en Python (sin compilar). En PowerShell:

```bash
$env:SUPERIFTTT_DEV_PYTHON = "C:\ruta\a\src-python\.venv\Scripts\python.exe"; pnpm tauri dev
```

Pasar las pruebas:

```bash
cd src-python && pytest -q
```

```bash
pnpm check && pnpm test
```

Algunas pruebas solo corren en Windows (Administrador de credenciales, Papelera, PowerShell, el OCR real). En Linux o Mac se saltan solas.

### Generar el instalador (Windows)

En orden, desde PowerShell en la raíz del proyecto:

1. `.\scripts\fetch_vendor.ps1` descarga Tesseract (versión fijada y comprobada).
2. `.\scripts\build_engine.ps1` compila el motor y pasa una autocomprobación del resultado.
3. `.\scripts\build_app.ps1` compila la ventana y el armazón.
4. `.\scripts\build_installer.ps1 -Version 0.1.0` genera `build\installer\SuperIFTTT-Setup-0.1.0.exe` (necesita Inno Setup 6).

Para una versión de verdad con los archivos firmados, usa `.\scripts\release.ps1 -Version 0.1.0`, que lo hace todo y además firma. Necesita el certificado de firma de código.

### Comprobaciones automáticas en GitHub

Con cada cambio que se sube, GitHub pasa todas las pruebas en Linux y en Windows. En la rama `main` además genera el `Setup.exe` de verdad, lo instala en un Windows limpio, abre la aplicación, comprueba que todo funciona, la desinstala y comprueba que no queda nada. Si algo falla, lo verás en la pestaña Actions del repositorio, y desde ahí se puede descargar el instalador generado.


## Carpetas del proyecto

- `src/`: la ventana (Svelte).
- `src-tauri/`: el armazón (Rust, Tauri).
- `src-python/`: el motor y sus acciones (`superifttt/plugins/`).
- `scripts/`: scripts de compilación, instalador y comprobaciones.
- `tests/`: pruebas del motor, de la interfaz, de Windows y de punta a punta.
- `tools/license-issuer/`: herramienta interna para generar licencias. **No se entrega a los clientes.**
- `docs/`: diseño detallado y capturas.


## Estado

Hecho:
- Motor, las 7 acciones, editor de reglas, pantallas de historial, contraseñas, licencia y ajustes, y los dos temas.
- Instalador y pruebas automáticas.

Falta antes de vender:
- Confirmar que todo funciona en un Windows real: la primera pasada de las comprobaciones automáticas en GitHub lo dirá.
- Un certificado de firma de código, para que Windows no muestre el aviso de «aplicación desconocida».
- La razón social y las condiciones de uso (EULA) para el instalador.
- La versión en inglés de la interfaz.

El diseño técnico completo, con cada decisión y su motivo, está en `docs/DISENO_1-4.md` y `docs/DISENO_5-9.md`.
