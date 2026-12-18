# Seguridad

Si encuentras un fallo de seguridad en Super IFTTT Local, no abras una incidencia pública.
Usa el botón «Report a vulnerability» de la pestaña **Security** de este repositorio
(avisos privados de GitHub). Respondemos en un plazo de 7 días.

Cuenta qué versión usas, qué has hecho y qué ha pasado. Si puedes, añade una regla de ejemplo.
No incluyas contraseñas ni claves de licencia reales.

## Qué protege la aplicación

- Las contraseñas se guardan en el Administrador de credenciales de Windows. La base de datos
  y los registros solo guardan una referencia (`secret://…`) y los registros ocultan los valores.
- La interfaz no puede ejecutar nada por su cuenta: solo llama a una lista cerrada de comandos,
  y cada comando comprueba sus datos.
- Borrar reglas o contraseñas, y guardar reglas que borran archivos, ejecutan scripts o escriben
  en bases de datos, pide confirmación en una ventana de Windows que la interfaz no puede saltarse.
- Las variables `{{…}}` no se aceptan donde serían peligrosas: el SQL, la ruta del script, el
  servidor de correo y el dominio de una URL.
- No hay ningún puerto de red abierto y no se envía nada a ningún servidor.
