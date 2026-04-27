"""
ws_server.py — Servidor WebSocket local
Conecta jarvis.py con sphere.html en tiempo real.
Puerto: 8765 (localhost únicamente)

Mensajes que envía:
  {"event": "speaking_start"}
  {"event": "speaking_end"}
  {"event": "listening"}
  {"event": "clap", "count": 1}
"""

import asyncio
import json
import threading
import logging

logging.getLogger("websockets").setLevel(logging.WARNING)


class JarvisWSServer:
    def __init__(self, host="localhost", port=8765):
        self.host = host
        self.port = port
        self._clients: set = set()
        self._loop: asyncio.AbstractEventLoop = None
        self._thread: threading.Thread = None
        self._server = None

    #  Arranque en hilo separado (para no bloquear el hilo principal)
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        import time; time.sleep(0.3)

    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self):
        try:
            import websockets
            self._server = await websockets.serve(
                self._handler, self.host, self.port
            )
            print(f"  [ws] Servidor WebSocket en ws://{self.host}:{self.port}")
            await self._server.wait_closed()
        except Exception as e:
            print(f"  [ws] Error al iniciar servidor: {e}")

    async def _handler(self, websocket):
        self._clients.add(websocket)
        print(f"  [ws] Esfera conectada ({len(self._clients)} cliente/s)")
        try:
            await websocket.wait_closed()
        finally:
            self._clients.discard(websocket)

    #  API pública — llamar desde cualquier hilo

    def emit(self, event: str, **kwargs):
        """Envía un evento a todos los clientes conectados."""
        if not self._loop or not self._clients:
            return
        payload = json.dumps({"event": event, **kwargs})
        asyncio.run_coroutine_threadsafe(
            self._broadcast(payload), self._loop
        )

    async def _broadcast(self, payload: str):
        dead = set()
        for ws in self._clients:
            try:
                await ws.send(payload)
            except Exception:
                dead.add(ws)
        self._clients -= dead

    def stop(self):
        if self._server:
            self._server.close()