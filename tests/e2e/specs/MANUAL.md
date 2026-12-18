# Pruebas manuales de release (no automatizables con WebDriver)

Ejecutar en una VM Windows 10 22H2 limpia **y** en Windows 11 24H2, con el Setup firmado.

| ID | Paso | Resultado esperado |
|----|------|--------------------|
| M-01 | Doble clic en `SuperIFTTT-Setup-x.y.z.exe` sin WebView2 (Win10 LTSC) | Instala WebView2 y la app; icono en el escritorio; se abre la ventana |
| M-02 | Instalar «solo para mí» sin admin | Instala en `%LOCALAPPDATA%\Programs`; funciona igual |
| M-03 | Doble clic en el icono del escritorio | Abre la app en < 3 s; ninguna consola visible |
| M-04 | Borrar regla | Aparece el diálogo NATIVO «Eliminar/Cancelar»; Cancelar no borra |
| M-05 | Reiniciar Windows con autoarranque activado | Arranca minimizada en la bandeja; reglas cron se ejecutan |
| M-06 | `Ctrl+Alt+Space` con la app en la bandeja | Muestra/oculta la ventana |
| M-07 | Instalar la versión siguiente encima con la app abierta | Cierra la app, actualiza, conserva reglas y licencia |
| M-08 | Desinstalar → «No» a borrar datos; reinstalar | Reglas y licencia siguen ahí |
| M-09 | Desinstalar → «Sí» | `%APPDATA%\SuperIFTTT` borrado y credenciales `SuperIFTTT` ausentes en el Administrador de credenciales |
| M-10 | Atrasar el reloj 3 días | Banner de solo lectura; las reglas siguen ejecutándose; editar bloqueado |
| M-11 | OCR de una factura escaneada en español | Texto reconocido; sin ventana de consola de Tesseract |
| M-12 | SmartScreen/Defender sobre Setup y exe firmados | Sin aviso de «editor desconocido» |
| M-13 | Pantalla 150 % y 200 % DPI, ambos temas | Sin texto cortado; fuente pixel nítida en títulos Hacker |
