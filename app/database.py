"""
app/database.py
"""

import time

import httpx
from postgrest._sync.client import SyncPostgrestClient
from postgrest.utils import SyncClient as _ClientePostgrest
from storage3._sync.client import SyncStorageClient
from storage3.utils import SyncClient as _ClienteStorage
from supabase import create_client, Client
from app.config import settings


class _TransporteConReintento(httpx.HTTPTransport):
    """Reintenta cuando la conexión con Supabase se cayó antes de responder.

    Supabase cierra las conexiones inactivas; la siguiente petición que intenta
    reutilizarla falla con "Connection reset by peer". Se reintenta siempre que
    la petición no alcanzó a enviarse (conexión o escritura) y, en lecturas
    (GET/HEAD), también si se cortó al recibir la respuesta.
    """

    INTENTOS = 3

    def handle_request(self, request):
        for intento in range(self.INTENTOS):
            try:
                return super().handle_request(request)
            except httpx.TransportError as e:
                no_enviada = isinstance(e, (httpx.ConnectError, httpx.WriteError, httpx.PoolTimeout))
                lectura = request.method in ("GET", "HEAD") and isinstance(
                    e, (httpx.ReadError, httpx.RemoteProtocolError))
                if not (no_enviada or lectura) or intento == self.INTENTOS - 1:
                    raise
                time.sleep(0.15 * (intento + 1))


def _sesion(clase, base_url, headers, timeout, verify=True):
    # HTTP/1.1 con varias conexiones: con HTTP/2 todas las peticiones simultáneas
    # viajan por una sola conexión y, si Supabase la corta, fallan todas juntas
    # (una pestaña que hace 6 consultas a la vez mostraba "Network error").
    return clase(
        base_url=base_url, headers=headers, timeout=timeout, follow_redirects=True,
        transport=_TransporteConReintento(verify=bool(verify), http2=False),
    )


SyncPostgrestClient.create_session = (
    lambda self, base_url, headers, timeout, verify=True:
        _sesion(_ClientePostgrest, base_url, headers, timeout, verify))
SyncStorageClient._create_session = (
    lambda self, base_url, headers, timeout, verify=True:
        _sesion(_ClienteStorage, base_url, headers, timeout, verify))

supabase: Client = create_client(
    settings.SUPABASE_URL,
    settings.SUPABASE_KEY,
)


def una_fila(query):
    """Ejecuta la consulta y devuelve la fila, o None si no existe.

    maybe_single().execute() devuelve None cuando no hay filas, no una
    respuesta con .data vacío: leerlo directo lanza AttributeError y el
    endpoint responde 500 en lugar del 404 que corresponde.
    """
    res = query.maybe_single().execute()
    return res.data if res else None