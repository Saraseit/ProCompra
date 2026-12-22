"""
main.py
-------
Punto de entrada del servidor FastAPI.
Ejecutar con: uvicorn main:app --reload
"""

import logging

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import settings

app = FastAPI(
    title="ProCompra API",
    description="Sistema de órdenes de compra — Minimal 4.0",
    version="1.0.0",
    redirect_slashes=False,
)

# ── Errores inesperados ───────────────────────────────
# Va antes que CORS para quedar por dentro: así hasta un error 500 lleva las
# cabeceras CORS y el navegador muestra el mensaje en vez de "Network error".
@app.middleware("http")
async def errores_con_cors(request: Request, call_next):
    try:
        return await call_next(request)
    except httpx.TransportError:
        logging.exception("Sin conexión con Supabase en %s %s", request.method, request.url.path)
        return JSONResponse(status_code=503, content={
            "detail": "No hubo conexión con la base de datos. Intenta de nuevo en unos segundos."})
    except Exception:
        logging.exception("Error inesperado en %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={
            "detail": "Error interno del servidor. Si se repite, avisa al administrador."})


# ── CORS ──────────────────────────────────────────────
# Permite que el frontend React se comunique con el backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:5174",
        "https://pro-compra-front.vercel.app",
        settings.FRONTEND_URL,
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Rutas ─────────────────────────────────────────────
from app.api import proveedores, requerimientos, ordenes, usuarios, reportes, adjuntos, facturas, ajustes, avisos, precios, pagos, propago, cancelaciones
app.include_router(proveedores.router, prefix="/api")
app.include_router(requerimientos.router, prefix="/api")
app.include_router(ordenes.router, prefix="/api")
app.include_router(usuarios.router, prefix="/api")
app.include_router(reportes.router, prefix="/api")
app.include_router(adjuntos.router, prefix="/api")
app.include_router(facturas.router, prefix="/api")
app.include_router(ajustes.router, prefix="/api")
app.include_router(avisos.router, prefix="/api")
app.include_router(precios.router, prefix="/api")
app.include_router(pagos.router, prefix="/api")
app.include_router(propago.router, prefix="/api")
app.include_router(cancelaciones.router, prefix="/api")

# ── Health check ──────────────────────────────────────
@app.get("/")
def root():
    return {"status": "ok", "proyecto": "ProCompra"}