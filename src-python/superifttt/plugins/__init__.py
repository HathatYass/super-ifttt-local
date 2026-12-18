"""Plugins internos (v1). Lista EXPLÍCITA: es lo que Nuitka compila.

Todos cumplen el mismo contrato que tendrán los plugins externos de v2
(ActionPlugin, PluginManifest, execute(ctx, params) -> Result).
Utilidades comunes (rutas seguras, procesos en Windows): plugins/_common.py.
"""

from superifttt.plugins.email_smtp import EmailSmtpPlugin
from superifttt.plugins.files import FilesPlugin
from superifttt.plugins.http_request import HttpRequestPlugin
from superifttt.plugins.notify import NotifyPlugin
from superifttt.plugins.ocr import OcrPlugin
from superifttt.plugins.run_script import RunScriptPlugin
from superifttt.plugins.sqlite_query import SqliteQueryPlugin

BUILTIN_PLUGINS = (
    FilesPlugin,
    HttpRequestPlugin,
    EmailSmtpPlugin,
    NotifyPlugin,
    RunScriptPlugin,
    SqliteQueryPlugin,
    OcrPlugin,
)
